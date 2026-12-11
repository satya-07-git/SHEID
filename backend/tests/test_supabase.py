"""Provider responses are mocked; PostgreSQL policy/auth-session checks use an isolated real DB.

Hosted Google consent, real Auth/Storage, and project advisors require the user's project login.
"""
import base64
from contextlib import contextmanager
import hashlib,json,os,time,uuid
from pathlib import Path
import httpx,psycopg,pytest
from psycopg import sql
from fastapi import HTTPException
from fastapi.testclient import TestClient
from backend.app import main,security,supabase_auth
from backend.app.object_store import SupabaseObjects

ROOT=Path(__file__).resolve().parents[2]
URL='https://unit-project.supabase.co'

def token(user,session,**extra):
    claims={'sub':str(user),'session_id':str(session),'iss':URL+'/auth/v1','aud':'authenticated','exp':int(time.time())+3600,**extra}
    payload=base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip('=')
    return 'header.'+payload+'.fixture-signature'

@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setattr(supabase_auth,'AUTH_MODE','supabase');monkeypatch.setattr(supabase_auth,'SUPABASE_URL',URL);monkeypatch.setattr(supabase_auth,'PUBLISHABLE_KEY','sb_publishable_fixture')

@pytest.fixture
def isolated_identity_db(monkeypatch,configured):
    name='shield_auth_test_'+uuid.uuid4().hex[:12]
    admin=os.environ['ADMIN_DATABASE_URL'];target=admin.rsplit('/',1)[0]+'/'+name
    roles={name+'_app',name+'_worker'}
    with psycopg.connect(admin,autocommit=True) as connection:
        connection.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
    try:
        with psycopg.connect(target) as connection:
            # Minimal stand-ins for managed tables; never change the shared/local demo's auth schema.
            connection.execute("CREATE SCHEMA auth; CREATE TABLE auth.users(id uuid PRIMARY KEY,email text,email_confirmed_at timestamptz,is_anonymous boolean DEFAULT false,banned_until timestamptz,deleted_at timestamptz); CREATE TABLE auth.sessions(id uuid PRIMARY KEY,user_id uuid REFERENCES auth.users,not_after timestamptz); CREATE SCHEMA storage; CREATE TABLE storage.buckets(id text PRIMARY KEY,name text,public boolean,file_size_limit bigint,allowed_mime_types text[])")
            connection.execute("ALTER TABLE auth.users ENABLE ROW LEVEL SECURITY; ALTER TABLE auth.sessions ENABLE ROW LEVEL SECURITY; CREATE FUNCTION auth.uid() RETURNS uuid LANGUAGE sql STABLE AS $$ SELECT (nullif(current_setting('request.jwt.claims',true),'')::jsonb->>'sub')::uuid $$")
            for role in ['anon','authenticated']:
                if not connection.execute('SELECT 1 FROM pg_roles WHERE rolname=%s',(role,)).fetchone():connection.execute(sql.SQL('CREATE ROLE {} NOLOGIN').format(sql.Identifier(role)))
            baseline=next((ROOT/'supabase/migrations').glob('*_shield_private_backend.sql')).read_text(encoding='utf-8')
            baseline=baseline.replace('shield_app',name+'_app').replace('shield_worker',name+'_worker')
            connection.execute(baseline)
            for suffix in ['*_harden_shield_advisors.sql','*_optimize_tenant_setting_initplan.sql','*_upload_part_cleanup_progress.sql']:
                connection.execute(next((ROOT/'supabase/migrations').glob(suffix)).read_text(encoding='utf-8'))
            connection.execute(next((ROOT/'supabase/migrations').glob('*_role_access.sql')).read_text(encoding='utf-8').replace('shield_app',name+'_app'))
            connection.execute(next((ROOT/'supabase/migrations').glob('*_admin_p1.sql')).read_text(encoding='utf-8').replace('shield_app',name+'_app'))
            connection.execute(next((ROOT/'supabase/migrations').glob('*_remaining_product.sql')).read_text(encoding='utf-8').replace('shield_app',name+'_app'))
            connection.execute(next((ROOT/'supabase/migrations').glob('*_schema_hygiene.sql')).read_text(encoding='utf-8').replace('shield_app',name+'_app'))
            tenant,site,actor,auth_id,session=[uuid.uuid4() for _ in range(5)]
            connection.execute("INSERT INTO auth.users(id,email,email_confirmed_at) VALUES(%s,'invited@example.test',now())",(auth_id,))
            connection.execute('INSERT INTO auth.sessions(id,user_id) VALUES(%s,%s)',(session,auth_id))
            connection.execute("INSERT INTO shield.tenants VALUES(%s,'Synthetic Auth test')",(tenant,))
            connection.execute("INSERT INTO shield.sites(id,tenant_id,name) VALUES(%s,%s,'Synthetic site')",(site,tenant))
            connection.execute("INSERT INTO shield.users(id,tenant_id,identifier,display_name,password_hash,auth_user_id) VALUES(%s,%s,'invited@example.test','Fixture actor','supabase-managed',%s)",(actor,tenant,auth_id))
            connection.execute("INSERT INTO shield.memberships(tenant_id,user_id,site_id,role,active) VALUES(%s,%s,%s,'reporter',true)",(tenant,actor,site))
        @contextmanager
        def scoped(tenant_id=None):
            from psycopg.rows import dict_row
            with psycopg.connect(target,row_factory=dict_row) as connection:
                connection.execute(sql.SQL('SET ROLE {}').format(sql.Identifier(name+'_app')))
                connection.execute('SET LOCAL search_path=shield,extensions,public')
                connection.execute("SELECT set_config('app.tenant_id',%s,true)",(str(tenant_id) if tenant_id else '',))
                yield connection
        monkeypatch.setattr(security,'transaction',scoped);monkeypatch.setattr(main,'transaction',scoped)
        from backend.app import access
        monkeypatch.setattr(access,'transaction',scoped)
        bearer=token(auth_id,session)
        def user_response(url,**kwargs):
            assert url==URL+'/auth/v1/user'
            if kwargs['headers']['Authorization']!='Bearer '+bearer:return httpx.Response(401,json={'message':'Invalid token'})
            return httpx.Response(200,json={'id':str(auth_id),'email_confirmed_at':'2026-12-04T00:00:00Z','user_metadata':{'role':'reviewer','tenant_id':str(uuid.uuid4())}})
        monkeypatch.setattr(supabase_auth.HTTP_CLIENT,'get',user_response)
        yield {'url':target,'token':bearer,'user':actor,'auth':auth_id,'session':session,'site':site,'tenant':tenant,'role':name+'_app','worker_role':name+'_worker'}
    finally:
        with psycopg.connect(admin,autocommit=True) as connection:
            connection.execute(sql.SQL('DROP DATABASE {} WITH (FORCE)').format(sql.Identifier(name)))
            for role in roles:connection.execute(sql.SQL('DROP ROLE IF EXISTS {}').format(sql.Identifier(role)))

def test_provider_auth_preserves_rbac_csrf_and_live_revocation(isolated_identity_db):
    f=isolated_identity_db
    with TestClient(main.app,raise_server_exceptions=False) as client:
        client.headers['Authorization']='Bearer '+f['token']
        session=client.get('/api/v1/session');assert session.status_code==200,session.text
        assert session.json()['data']['id']==str(f['user'])
        assert session.json()['data']['memberships'][0]['role']=='reporter'
        assert 'HttpOnly' in session.headers['set-cookie']
        assert client.get('/api/v1/cases',params={'site_id':str(f['site'])}).status_code==403
        report={'client_report_id':str(uuid.uuid4()),'site_id':str(f['site']),'observed_at':'2026-12-04T00:00:00Z','landmark_text':'Synthetic Supabase fixture'}
        assert client.post('/api/v1/reports',json=report).status_code==403
        client.headers.update({'Origin':'http://testserver','X-CSRF-Token':session.json()['data']['csrf_token'],'Idempotency-Key':str(uuid.uuid4())})
        result=client.post('/api/v1/reports',json=report);assert result.status_code==201,result.text
        client.headers.pop('Authorization')
        # Private browser image/link requests can use the HttpOnly provider cookie.
        assert client.get('/api/v1/reports/'+result.json()['data']['report_id']).status_code==200
        with psycopg.connect(f['url']) as connection:connection.execute('DELETE FROM auth.sessions WHERE id=%s',(f['session'],))
        assert client.get('/api/v1/session').status_code==401

def test_unassigned_identity_and_legacy_cookie_cannot_bypass_supabase(isolated_identity_db):
    f=isolated_identity_db
    with TestClient(main.app,raise_server_exceptions=False) as client:
        client.cookies.set('shield_session','some-old-local-cookie')
        assert client.get('/api/v1/session').status_code==401
        assert client.post('/api/v1/session/login',json={'identifier':'reporter@shield.demo','password':'fixture'}).status_code==404
        client.headers['Authorization']='Bearer '+f['token']
        with psycopg.connect(f['url']) as connection:connection.execute('UPDATE shield.users SET auth_user_id=NULL WHERE id=%s',(f['user'],))
        response=client.get('/api/v1/session');assert response.status_code==403
        assert 'Access not configured' in response.json()['detail']
        config=client.get('/api/v1/auth/config').json()['data'];assert 'secret_key' not in config and config['publishable_key'].startswith('sb_publishable_')

def test_large_photo_chunks_retry_without_replacing_original(isolated_identity_db,monkeypatch,tmp_path):
    from backend.app.object_store import LocalObjects
    f=isolated_identity_db;store=LocalObjects(tmp_path/'photos')
    monkeypatch.setattr(main,'OBJECTS',store)
    data=b'fixture-original-'+b'x'*(4*1024*1024)
    with TestClient(main.app,raise_server_exceptions=False) as client:
        client.headers['Authorization']='Bearer '+f['token']
        session=client.get('/api/v1/session').json()['data']
        client.headers.update({'Origin':'http://testserver','X-CSRF-Token':session['csrf_token']})
        def create(path,body,status=201):
            response=client.post('/api/v1'+path,json=body,headers={'Idempotency-Key':str(uuid.uuid4())})
            assert response.status_code==status,response.text
            return response.json()['data']
        report=create('/reports',{'client_report_id':str(uuid.uuid4()),'site_id':str(f['site']),'observed_at':'2026-12-04T00:00:00Z','landmark_text':'Synthetic chunk fixture'})
        media=create('/reports/'+report['report_id']+'/media',{'client_media_id':str(uuid.uuid4()),'mime':'image/png','size_bytes':len(data),'sha256':hashlib.sha256(data).hexdigest(),'purpose':'source'})
        url=media['upload_url'];chunk=media['upload_chunk_bytes'];mid=media['media_id']
        assert chunk==3*1024*1024
        assert client.put(url+'&chunk_offset=1',content=b'x').status_code==422
        assert client.put(url+'&chunk_offset=0',content=data[:chunk]).status_code==200
        assert client.put(url+'&chunk_offset=0',content=data[:chunk]).status_code==200
        assert client.put(url+'&chunk_offset=0',content=b'z'*chunk).status_code==409
        assert client.put(url+'&chunk_offset='+str(chunk),content=data[chunk:]).status_code==200
        # A lost final response may replay only the last range after parts were deleted.
        assert client.put(url+'&chunk_offset='+str(chunk),content=data[chunk:]).status_code==200
        assert client.put(url+'&chunk_offset='+str(chunk),content=b'z'*len(data[chunk:])).status_code==409
        assert not store.exists(mid+'-part-0.upload') and not store.exists(mid+'-part-'+str(chunk)+'.upload')
        with psycopg.connect(f['url']) as connection:
            key=connection.execute('SELECT object_key FROM shield.media_assets WHERE id=%s',(mid,)).fetchone()[0]
            assert store.read(key)==data
            derivative=str(uuid.uuid4())+'.jpg';store.write(derivative,b'fixture','image/jpeg')
            connection.execute("UPDATE shield.media_assets SET state='ready',derivative_key=%s,sha256=%s WHERE id=%s",(derivative,hashlib.sha256(data).hexdigest(),mid))
            connection.execute("UPDATE shield.memberships SET role='reviewer' WHERE user_id=%s",(f['user'],))
        instruction=client.get('/api/v1/media/'+mid+'/download?variant=original').json()['data']
        original=b''
        for offset in (0,chunk):
            response=client.get(instruction['url']+'&chunk_offset='+str(offset))
            assert response.status_code==206
            assert len(response.content)<=chunk
            original+=response.content
        assert original==data
        with psycopg.connect(f['url']) as connection:connection.execute('UPDATE shield.memberships SET active=false WHERE user_id=%s',(f['user'],))
        assert client.get(instruction['url']+'&chunk_offset=0').status_code==404

def test_worker_trigger_requires_exact_secret_and_fences_overlap(monkeypatch):
    import hmac
    from backend.app import scheduled
    from starlette.requests import Request
    secret='fixture-worker-secret-'+'x'*32
    monkeypatch.setenv('SHIELD_WORKER_TRIGGER_SECRET',secret)
    def request(auth):return Request({'type':'http','headers':[(b'authorization',auth.encode())]})
    for auth in ('','Bearer wrong','Bearer '+secret+'x','Bearer é'):
        with pytest.raises(HTTPException) as exc:scheduled.run_jobs(request(auth))
        assert exc.value.status_code==401
    @contextmanager
    def locked():yield object()
    monkeypatch.setattr(scheduled,'transaction',locked)
    monkeypatch.setattr(scheduled,'one',lambda *a:{'acquired':False})
    stamp=str(int(time.time()))
    signature=hmac.new(secret.encode(),(stamp+':shield-worker-v1').encode(),hashlib.sha256).hexdigest()
    assert scheduled.run_jobs(request('SHIELD-HMAC '+stamp+':'+signature))=={'processed':0,'busy':True}
    stale=str(int(time.time())-120)
    signature=hmac.new(secret.encode(),(stale+':shield-worker-v1').encode(),hashlib.sha256).hexdigest()
    with pytest.raises(HTTPException) as exc:scheduled.run_jobs(request('SHIELD-HMAC '+stale+':'+signature))
    assert exc.value.status_code==401

def test_scheduler_rejects_a_pool_that_would_deadlock(monkeypatch):
    from backend.app.db import configured_pool_size
    monkeypatch.setenv('SHIELD_WORKER_TRIGGER_SECRET','fixture-trigger-key')
    monkeypatch.setenv('SHIELD_DB_POOL_SIZE','1')
    with pytest.raises(RuntimeError,match='at least two'):configured_pool_size()
    monkeypatch.setenv('SHIELD_DB_POOL_SIZE','2')
    assert configured_pool_size()==2

def test_expired_chunk_cleanup_advances_and_retries_small_assets(isolated_identity_db,monkeypatch,tmp_path):
    from backend.app import worker
    from backend.app.object_store import LocalObjects
    f=isolated_identity_db;store=LocalObjects(tmp_path/'parts')
    monkeypatch.setattr(worker,'OBJECTS',store)
    # Reuse the fixture's correctly tenant-scoped database wrapper.
    monkeypatch.setattr(worker,'transaction',main.transaction)
    with psycopg.connect(f['url']) as connection:
        report=uuid.uuid4()
        connection.execute("INSERT INTO shield.reports(id,tenant_id,site_id,reporter_id,client_report_id,payload_hash,category,location_source,observed_at,landmark_text,description,schema_version,privacy_notice_version) VALUES(%s,%s,%s,%s,%s,'fixture','other','landmark',now(),'Fixture cleanup','Synthetic',1,'demo-1')",(report,f['tenant'],f['site'],f['user'],uuid.uuid4()))
        assets=[]
        for _ in range(25):
            mid=uuid.uuid4();assets.append(mid)
            connection.execute("INSERT INTO shield.media_assets(id,tenant_id,report_id,client_media_id,uploader_id,purpose,mime,size_bytes,state,created_at) VALUES(%s,%s,%s,%s,%s,'source','image/png',10,'expired',now()-interval '2 days')",(mid,f['tenant'],report,uuid.uuid4(),f['user']))
            store.write(str(mid)+'-part-0.upload',b'0123456789','image/png')
    worker.sweep(f['tenant'],deadline=time.monotonic()-1)
    assert all(store.exists(str(mid)+'-part-0.upload') for mid in assets)
    worker.sweep(f['tenant'],deadline=time.monotonic()+30)
    with psycopg.connect(f['url']) as connection:
        assert connection.execute('SELECT count(*) FROM shield.media_assets WHERE upload_parts_cleaned_at IS NOT NULL').fetchone()[0]==24
    original_delete=store.delete
    monkeypatch.setattr(store,'delete',lambda key:(_ for _ in ()).throw(OSError('Fixture retry')))
    worker.sweep(f['tenant'],deadline=time.monotonic()+30)
    monkeypatch.setattr(store,'delete',original_delete)
    worker.sweep(f['tenant'],deadline=time.monotonic()+30)
    with psycopg.connect(f['url']) as connection:
        assert connection.execute('SELECT count(*) FROM shield.media_assets WHERE upload_parts_cleaned_at IS NOT NULL').fetchone()[0]==25
    assert all(not store.exists(str(mid)+'-part-0.upload') for mid in assets)

def test_scheduled_maintenance_precedes_a_job_that_consumes_its_budget(monkeypatch):
    import hmac
    from backend.app import scheduled,worker
    from starlette.requests import Request
    secret='fixture-scheduler-'+32*'x';monkeypatch.setenv('SHIELD_WORKER_TRIGGER_SECRET',secret)
    stamp=str(int(time.time()));signature=hmac.new(secret.encode(),(stamp+':shield-worker-v1').encode(),hashlib.sha256).hexdigest()
    request=Request({'type':'http','headers':[(b'authorization',('SHIELD-HMAC '+stamp+':'+signature).encode())]})
    @contextmanager
    def locked():yield object()
    monkeypatch.setattr(scheduled,'transaction',locked);monkeypatch.setattr(scheduled,'one',lambda *a:{'acquired':True})
    clock=[0];events=[]
    monkeypatch.setattr(scheduled.time,'monotonic',lambda:clock[0])
    monkeypatch.setattr(worker,'tenant_ids',lambda:['fixture-tenant'])
    monkeypatch.setattr(worker,'repair',lambda tenant:events.append('repair'))
    monkeypatch.setattr(worker,'sweep',lambda tenant,deadline:events.append('sweep'))
    monkeypatch.setattr(worker,'claim',lambda tenant:{'fixture':True})
    def process(job):events.append('process');clock[0]+=40
    monkeypatch.setattr(worker,'process',process)
    assert scheduled.run_jobs(request)['processed']==1
    assert events==['repair','sweep','process']

def test_private_schema_rls_and_auth_column_grants(isolated_identity_db):
    f=isolated_identity_db
    with psycopg.connect(f['url']) as connection:
        leaked=connection.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema='public'").fetchone()[0]
        assert leaked==0
        checks=connection.execute("SELECT relname,relrowsecurity,relforcerowsecurity FROM pg_class JOIN pg_namespace ON pg_namespace.oid=relnamespace WHERE nspname='shield' AND relkind='r'").fetchall()
        assert len(checks)==29 and all(row[1] and row[2] for row in checks)
        constraints={row[0] for row in connection.execute("SELECT conname FROM pg_constraint c JOIN pg_namespace n ON n.oid=c.connamespace WHERE n.nspname='shield' AND c.contype='c'").fetchall()}
        assert {'jobs_status_check','jobs_kind_check','media_assets_mime_check','results_kind_check'}<=constraints
        connection.execute(sql.SQL('SET ROLE {}').format(sql.Identifier(f['role'])))
        assert connection.execute('SELECT count(*) FROM shield.sites').fetchone()[0]==0
        connection.execute("SELECT set_config('request.jwt.claims',%s,true)",(json.dumps({'sub':str(f['auth'])}),))
        assert connection.execute('SELECT shield.identity_session_active(%s,%s)',(f['auth'],f['session'])).fetchone()[0]
        assert not connection.execute('SELECT shield.identity_session_active(%s,%s)',(uuid.uuid4(),f['session'])).fetchone()[0]
        with pytest.raises(psycopg.errors.InsufficientPrivilege):connection.execute('SELECT id FROM auth.sessions')
    with psycopg.connect(f['url']) as connection:
        connection.execute('SET ROLE authenticated')
        with pytest.raises(psycopg.errors.InsufficientPrivilege):connection.execute('SELECT * FROM shield.users')

def test_auth_rejects_expired_unverified_or_wrong_issuer(configured,monkeypatch):
    uid,sid=uuid.uuid4(),uuid.uuid4()
    monkeypatch.setattr(supabase_auth.HTTP_CLIENT,'get',lambda *a,**kw:httpx.Response(200,json={'id':str(uid),'email_confirmed_at':'2026-12-04T00:00:00Z'}))
    for value in [token(uid,sid,exp=0),token(uid,sid,iss='https://evil.example/auth/v1'),'invalid']:
        with pytest.raises(HTTPException) as exc:supabase_auth.verified_identity(value)
        assert exc.value.status_code==401
    monkeypatch.setattr(supabase_auth.HTTP_CLIENT,'get',lambda *a,**kw:httpx.Response(401))
    with pytest.raises(HTTPException) as exc:supabase_auth.verified_identity(token(uid,sid))
    assert exc.value.status_code==401

def test_auth_handles_null_factors_in_user_payload(configured,monkeypatch):
    uid,sid=uuid.uuid4(),uuid.uuid4()
    monkeypatch.setattr(supabase_auth.HTTP_CLIENT,'get',lambda *a,**kw:httpx.Response(200,json={'id':str(uid),'email':'user@example.test','email_confirmed_at':'2026-12-04T00:00:00Z','factors':None}))
    identity=supabase_auth.verified_identity(token(uid,sid))
    assert identity['mfa_enrolled'] is False

@pytest.mark.parametrize('status,code,expected',[(200,None,True),(404,'NoSuchKey',False),(404,None,False),(404,'NoSuchBucket',None),(403,'InvalidJWT',None),(503,None,None)])
def test_storage_exists_distinguishes_missing_object_from_access_failure(status,code,expected):
    def handle(request):
        assert '/object/info/shield-evidence/fixture.jpg' in str(request.url)
        assert request.headers['apikey']=='sb_secret_fixture' and 'Authorization' not in request.headers
        return httpx.Response(status,json={'code':code} if code else {})
    store=SupabaseObjects(URL,'sb_secret_fixture',client=httpx.Client(transport=httpx.MockTransport(handle)))
    if expected is None:
        with pytest.raises(OSError):store.exists('fixture.jpg')
    else:assert store.exists('fixture.jpg') is expected

def test_storage_is_private_bounded_and_does_not_overwrite():
    objects={}
    def handle(request):
        key=request.url.path.split('/')[-1]
        if request.method=='POST':
            assert request.headers['x-upsert']=='false';objects[key]=request.content;return httpx.Response(200,json={})
        if request.method=='GET':return httpx.Response(200,content=objects[key])
        if request.method=='DELETE':return httpx.Response(200,json={})
        raise AssertionError('Unexpected storage operation')
    store=SupabaseObjects(URL,'sb_secret_fixture',client=httpx.Client(transport=httpx.MockTransport(handle)))
    store.write('fixture.jpg',b'fixture','image/jpeg');assert store.read('fixture.jpg')==b'fixture'
    for key in ['../private','/etc/passwd','a/b','..','a\\b']:
        with pytest.raises(ValueError):store.read(key)
    with pytest.raises(ValueError):store.write('big.jpg',b'x'*(5242880+1),'image/jpeg')

def test_transfer_refuses_nonempty_target_then_preserves_ids_bytes_and_serial_sequence(isolated_identity_db):
    from scripts.supabase_transfer import transfer
    fixture=isolated_identity_db
    class Objects:
        def __init__(self):self.data={}
        def exists(self,key):return key in self.data
        def write(self,key,data,mime):self.data[key]=data
        def read(self,key):return self.data[key]
    objects=Objects()
    with pytest.raises(RuntimeError,match='not empty'):
        transfer(os.environ['ADMIN_DATABASE_URL'],fixture['url'],objects,media_root=main.MEDIA)
    # Only this test's disposable database is emptied; the live source is read-only throughout.
    with psycopg.connect(fixture['url']) as connection:connection.execute('TRUNCATE shield.tenants CASCADE')
    dry=transfer(os.environ['ADMIN_DATABASE_URL'],fixture['url'],objects,media_root=main.MEDIA)
    assert dry['mode']=='dry-run' and dry['source_counts']['reports']>0 and not objects.data
    result=transfer(os.environ['ADMIN_DATABASE_URL'],fixture['url'],objects,apply=True,media_root=main.MEDIA)
    assert result['source_preserved'] and result['object_checksums_verified']==len(objects.data)
    with psycopg.connect(fixture['url']) as connection:
        assert connection.execute('SELECT count(*) FROM shield.sessions').fetchone()[0]==0
        assert connection.execute("SELECT count(*) FROM shield.users WHERE password_hash<>'supabase-managed'").fetchone()[0]==0
        maximum=connection.execute('SELECT max(id) FROM shield.change_log').fetchone()[0]
        next_id=connection.execute("SELECT nextval('shield.change_log_id_seq')").fetchone()[0]
        assert next_id>maximum

def test_identity_binding_preserves_existing_actor_and_allows_an_expired_ban(isolated_identity_db):
    from scripts.supabase_bind_user import bind
    f=isolated_identity_db
    with psycopg.connect(f['url']) as connection:
        connection.execute("UPDATE auth.users SET banned_until=now()-interval '1 day' WHERE id=%s",(f['auth'],))
        bind(connection,f['user'],f['auth'])
        assert connection.execute('SELECT auth_user_id FROM shield.users WHERE id=%s',(f['user'],)).fetchone()[0]==f['auth']
        assert connection.execute('SELECT role FROM shield.memberships WHERE user_id=%s',(f['user'],)).fetchone()[0]=='reporter'

def test_identity_failure_never_acquires_a_database_connection(configured,monkeypatch):
    from starlette.requests import Request
    def unavailable(token):raise HTTPException(503,'Identity service unavailable')
    def forbidden_transaction(*args,**kwargs):raise AssertionError('Identity verification reserved a DB connection')
    monkeypatch.setattr(supabase_auth,'verified_identity',unavailable)
    monkeypatch.setattr(security,'transaction',forbidden_transaction)
    request=Request({'type':'http','method':'GET','headers':[(b'authorization',b'Bearer fixture')],'path':'/api/v1/session'})
    with pytest.raises(HTTPException) as exc:security.actor(request)
    assert exc.value.status_code==503

def test_supabase_runtime_schema_fails_closed(monkeypatch):
    from backend.app.db import configured_schema
    monkeypatch.setenv('AUTH_MODE','supabase');monkeypatch.delenv('SHIELD_DB_SCHEMA',raising=False)
    assert configured_schema()=='shield'
    monkeypatch.setenv('SHIELD_DB_SCHEMA','public')
    with pytest.raises(RuntimeError,match='private shield'):configured_schema()

def test_worker_can_enumerate_tenants_without_scope_but_cannot_insert_domain_records(isolated_identity_db):
    fixture=isolated_identity_db
    with psycopg.connect(fixture['url']) as connection:
        connection.execute(sql.SQL('SET ROLE {}').format(sql.Identifier(fixture['worker_role'])))
        assert connection.execute('SELECT count(*) FROM shield.tenants').fetchone()[0]==1
        assert connection.execute('SELECT count(*) FROM shield.jobs').fetchone()[0]==0
        with pytest.raises(psycopg.errors.InsufficientPrivilege):connection.execute('INSERT INTO shield.audit_events(id) VALUES(gen_random_uuid())')

def test_private_pool_sets_schema_and_tenant_per_transaction_without_startup_options(isolated_identity_db,monkeypatch):
    from backend.app import db
    from psycopg.rows import dict_row
    from psycopg_pool import ConnectionPool
    f=isolated_identity_db
    def configure(connection):
        connection.execute(sql.SQL('SET ROLE {}').format(sql.Identifier(f['role'])));connection.commit()
    with ConnectionPool(f['url'],min_size=1,max_size=1,kwargs={'row_factory':dict_row,'prepare_threshold':None},configure=configure) as pool:
        monkeypatch.setattr(db,'POOL',pool);monkeypatch.setattr(db,'SCHEMA','shield')
        with db.transaction(f['tenant']) as connection:
            assert connection.execute('SHOW search_path').fetchone()['search_path']=='shield, extensions, public'
            assert connection.execute('SELECT count(*) AS n FROM sites').fetchone()['n']==1
        with db.transaction() as connection:assert connection.execute('SELECT count(*) AS n FROM sites').fetchone()['n']==0

def test_malformed_jwt_rejected_without_provider_call(configured,monkeypatch):
    def forbidden(*args,**kwargs):raise AssertionError('Malformed token triggered outbound Auth request')
    monkeypatch.setattr(supabase_auth.HTTP_CLIENT,'get',forbidden)
    for bad in ['not-a-jwt','a.b','a.b.c\r\nX-Test: 1','a.b c.d','a..c']:
        with pytest.raises(HTTPException) as exc:supabase_auth.verified_identity(bad)
        assert exc.value.status_code==401

def test_transfer_reports_and_clears_bound_auth_user_id(isolated_identity_db):
    from scripts.supabase_transfer import transfer
    f=isolated_identity_db
    src='shield_src_test_'+uuid.uuid4().hex[:12]
    admin=os.environ['ADMIN_DATABASE_URL'];src_url=admin.rsplit('/',1)[0]+'/'+src
    with psycopg.connect(admin,autocommit=True) as conn:conn.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(src)))
    try:
        with psycopg.connect(src_url) as conn:
            for m in sorted((ROOT/'migrations').glob('*.sql')):conn.execute(m.read_text(encoding='utf-8'))
            t,s,u,a=[uuid.uuid4() for _ in range(4)]
            conn.execute("INSERT INTO tenants VALUES(%s,'Src')",(t,))
            conn.execute("INSERT INTO sites(id,tenant_id,name) VALUES(%s,%s,'Site')",(s,t))
            conn.execute("INSERT INTO users(id,tenant_id,identifier,display_name,password_hash,auth_user_id) VALUES(%s,%s,'u@example.test','U','hash',%s)",(u,t,a))
        with psycopg.connect(f['url']) as conn:conn.execute('TRUNCATE shield.tenants CASCADE')
        class NoObjects:
            def exists(self,k):return False
        dry=transfer(src_url,f['url'],NoObjects(),apply=False)
        assert dry['bound_auth_users']==1
        applied=transfer(src_url,f['url'],NoObjects(),apply=True)
        assert applied['bound_auth_users_cleared']==1
        with psycopg.connect(f['url']) as conn:
            row=conn.execute('SELECT id,auth_user_id,password_hash FROM shield.users').fetchone()
            assert row==(u,None,'supabase-managed')
    finally:
        with psycopg.connect(admin,autocommit=True) as conn:conn.execute(sql.SQL('DROP DATABASE {} WITH (FORCE)').format(sql.Identifier(src)))

def test_transfer_preserves_explicit_owner_and_rejects_changed_bootstrap(isolated_identity_db):
    from scripts.supabase_transfer import transfer
    f=isolated_identity_db
    source_url=os.environ['ADMIN_DATABASE_URL']
    with psycopg.connect(source_url) as source:
        tenant=source.execute('SELECT id,name FROM tenants ORDER BY id LIMIT 1').fetchone()
        site=source.execute('SELECT id,tenant_id,name,active FROM sites WHERE tenant_id=%s ORDER BY id LIMIT 1',(tenant[0],)).fetchone()
    with psycopg.connect(f['url']) as c:
        c.execute('TRUNCATE shield.tenants CASCADE')
        c.execute('INSERT INTO shield.tenants VALUES(%s,%s)',tenant)
        c.execute('INSERT INTO shield.sites VALUES(%s,%s,%s,%s)',site)
        c.execute("INSERT INTO shield.users(id,tenant_id,identifier,display_name,password_hash,auth_user_id) VALUES(%s,%s,'owner@example.test','Owner','supabase-managed',%s)",(f['user'],tenant[0],f['auth']))
        for role in ('reviewer','tenant_admin'):
            c.execute('INSERT INTO shield.memberships(tenant_id,user_id,site_id,role,active) VALUES(%s,%s,%s,%s,true)',(tenant[0],f['user'],site[0],role))
        c.execute("INSERT INTO shield.audit_events VALUES(%s,%s,%s,'owner_onboarding',%s,'fixture',now())",(uuid.uuid4(),tenant[0],f['user'],f['user']))
        c.execute("UPDATE shield.sites SET name='Unexpected changed site'")
    class Objects:
        def __init__(self):self.data={}
        def exists(self,k):return k in self.data
        def write(self,k,data,mime):self.data[k]=data
        def read(self,k):return self.data[k]
    store=Objects()
    with pytest.raises(RuntimeError,match='reference differs'):
        transfer(source_url,f['url'],store,preserve_owner_auth_id=f['auth'],media_root=main.MEDIA)
    assert not store.data
    with psycopg.connect(f['url']) as c:c.execute('UPDATE shield.sites SET name=%s',(site[2],))
    dry=transfer(source_url,f['url'],store,preserve_owner_auth_id=f['auth'],media_root=main.MEDIA)
    assert not dry['target_empty'] and dry['bootstrap_counts']['users']==1
    result=transfer(source_url,f['url'],store,apply=True,preserve_owner_auth_id=f['auth'],media_root=main.MEDIA)
    with psycopg.connect(f['url']) as c:
        assert c.execute('SELECT auth_user_id FROM shield.users WHERE id=%s',(f['user'],)).fetchone()[0]==f['auth']
        assert c.execute('SELECT count(*) FROM shield.users').fetchone()[0]==result['counts_verified']['users']+1
        assert c.execute('SELECT count(*) FROM shield.memberships WHERE user_id=%s',(f['user'],)).fetchone()[0]==2
    with pytest.raises(RuntimeError,match='single active onboarding owner'):
        transfer(source_url,f['url'],store,preserve_owner_auth_id=f['auth'],media_root=main.MEDIA)

def test_supabase_runtime_validates_project_endpoints_and_stages_cleanly(tmp_path,monkeypatch):
    from scripts import supabase_runtime
    proj='abc123def456'
    assert supabase_runtime.validate_db_endpoint(f'postgresql://postgres.{proj}:pw@aws-0-ap-south-1.pooler.supabase.com:5432/postgres?sslmode=verify-full',proj,expected_users={'postgres'})[0].hostname=='aws-0-ap-south-1.pooler.supabase.com'
    with pytest.raises(ValueError,match='pooler username'):
        supabase_runtime.validate_db_endpoint('postgresql://postgres.otherproj:pw@aws-0-ap-south-1.pooler.supabase.com:5432/postgres?sslmode=verify-full',proj,expected_users={'postgres'})
    with pytest.raises(ValueError,match='hostname'):
        supabase_runtime.validate_db_endpoint('postgresql://postgres:pw@db.otherproj.supabase.co:5432/postgres?sslmode=verify-full',proj,expected_users={'postgres'})
    for bad in [
        f'postgresql://postgres.{proj}:pw@aws-0-ap-south-1.pooler.supabase.com:5432/postgres?sslmode=verify-full&sslmode=disable',
        f'postgresql://postgres.{proj}:pw@aws-0-ap-south-1.pooler.supabase.com:5432/postgres?sslmode=verify-full&host=evil.example',
        f'postgresql://postgres.{proj}:pw@aws-0-ap-south-1.pooler.supabase.com:5432/postgres?sslmode=verify-full&user=postgres.other',
    ]:
        with pytest.raises(ValueError,match='libpq'):
            supabase_runtime.validate_db_endpoint(bad,proj,expected_users={'postgres'})
    monkeypatch.setattr(supabase_runtime,'R',tmp_path)
    (tmp_path/'supabase').mkdir();cert=tmp_path/'supabase/prod-ca-2021.crt';cert.write_text('cert')
    assert supabase_runtime.container_cert_path(str(cert))=='/app/supabase/prod-ca-2021.crt'
    outside=tmp_path/'outside.crt';outside.write_text('cert')
    with pytest.raises(ValueError,match='supabase/'):supabase_runtime.container_cert_path(str(outside))
    monkeypatch.setenv('SUPABASE_PROJECT_REF',proj);monkeypatch.setenv('SUPABASE_URL',f'https://{proj}.supabase.co')
    monkeypatch.setenv('SUPABASE_PUBLISHABLE_KEY','sb_publishable_test');monkeypatch.setenv('SUPABASE_SECRET_KEY','sb_secret_test')
    monkeypatch.setenv('SUPABASE_ADMIN_DATABASE_URL',f'postgresql://postgres.{proj}:pw@aws-0-ap-south-1.pooler.supabase.com:5432/postgres?sslmode=verify-full')
    monkeypatch.setenv('SUPABASE_RUNTIME_DATABASE_URL','postgresql://aws-0-ap-south-1.pooler.supabase.com:5432/postgres?sslmode=verify-full')
    class DummyConn:
        def __init__(self,dsn):self.dsn=dsn
        def __enter__(self):return self
        def __exit__(self,*a):pass
        def execute(self,q,args=()):
            class Res:
                def __init__(self,v):self.v=v
                def fetchone(self):return self.v
            s=str(q)
            if 'pg_roles' in s:return Res((False,False))
            if 'current_user' in s:
                if f'shield_worker.{proj}' in self.dsn:raise psycopg.OperationalError('worker login failed')
                return Res(('shield_app',))
            return Res((0,))
    monkeypatch.setattr(supabase_runtime.psycopg,'connect',lambda dsn:DummyConn(dsn))
    with pytest.raises(psycopg.OperationalError):supabase_runtime.configure()
    assert not (tmp_path/'.runtime/supabase-api.env').exists()
    assert not (tmp_path/'.runtime/supabase-worker.env').exists()

def test_transfer_rejects_corrupted_original_bytes(isolated_identity_db,tmp_path):
    from scripts.supabase_transfer import transfer
    f=isolated_identity_db
    src='shield_src_bad_'+uuid.uuid4().hex[:12]
    admin=os.environ['ADMIN_DATABASE_URL'];src_url=admin.rsplit('/',1)[0]+'/'+src
    with psycopg.connect(admin,autocommit=True) as conn:conn.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(src)))
    try:
        with psycopg.connect(src_url) as conn:
            for m in sorted((ROOT/'migrations').glob('*.sql')):conn.execute(m.read_text(encoding='utf-8'))
            t,s,u,r,mid=[uuid.uuid4() for _ in range(5)]
            conn.execute("INSERT INTO tenants VALUES(%s,'Src')",(t,))
            conn.execute("INSERT INTO sites(id,tenant_id,name) VALUES(%s,%s,'Site')",(s,t))
            conn.execute("INSERT INTO users(id,tenant_id,identifier,display_name,password_hash) VALUES(%s,%s,'u@example.test','U','hash')",(u,t))
            conn.execute("INSERT INTO reports(id,tenant_id,site_id,reporter_id,client_report_id,payload_hash,category,landmark_text,location_source,observed_at,schema_version,privacy_notice_version) VALUES(%s,%s,%s,%s,%s,'h','dust_event','L','landmark',now(),1,'demo-1')",(r,t,s,u,uuid.uuid4()))
            conn.execute("INSERT INTO media_assets(id,tenant_id,report_id,client_media_id,uploader_id,purpose,state,mime,size_bytes,sha256,object_key) VALUES(%s,%s,%s,%s,%s,'source','quarantined','image/png',4,%s,'bad.upload')",(mid,t,r,uuid.uuid4(),u,'0'*64))
        (tmp_path/'bad.upload').write_bytes(b'corrupt')
        with psycopg.connect(f['url']) as conn:conn.execute('TRUNCATE shield.tenants CASCADE')
        class NoObjects:
            def exists(self,k):return False
        with pytest.raises(RuntimeError,match='media_assets.sha256'):
            transfer(src_url,f['url'],NoObjects(),apply=True,media_root=tmp_path)
    finally:
        with psycopg.connect(admin,autocommit=True) as conn:conn.execute(sql.SQL('DROP DATABASE {} WITH (FORCE)').format(sql.Identifier(src)))

def test_runtime_rejects_host_lists_and_unverified_tls():
    from scripts.supabase_runtime import validate_db_endpoint
    project='abc123def456'
    for host in ['evil.example,aws-0-ap-south-1.pooler.supabase.com','evil%2cexample.pooler.supabase.com']:
        with pytest.raises(ValueError,match='hostname'):
            validate_db_endpoint(f'postgresql://postgres.{project}:pw@{host}:5432/postgres?sslmode=verify-full',project)
    with pytest.raises(ValueError,match='verify-full'):
        validate_db_endpoint(f'postgresql://postgres.{project}:pw@aws-0-ap-south-1.pooler.supabase.com:5432/postgres?sslmode=require',project)

def test_private_env_write_failure_is_retryable_and_never_overwrites(tmp_path,monkeypatch):
    from scripts import supabase_runtime
    write_env=supabase_runtime.write_env
    p=tmp_path/'private.env'
    def flush_failure(*args):raise OSError('Storage flush failed')
    with monkeypatch.context() as patch:
        patch.setattr(supabase_runtime.os,'fsync',flush_failure)
        with pytest.raises(OSError):write_env(p,{'VALUE':'private'})
    assert not p.exists() and not list(tmp_path.iterdir())
    write_env(p,{'VALUE':'private'})
    assert p.stat().st_mode & 0o777 == 0o600
    with pytest.raises(FileExistsError):write_env(p,{'VALUE':'replacement'})
    assert p.read_text()=='VALUE=private\n'

def test_credential_capture_aborts_if_echo_cannot_be_disabled(tmp_path,monkeypatch):
    import warnings
    from scripts import supabase_credentials as capture
    monkeypatch.setattr(capture,'ROOT',tmp_path)
    monkeypatch.setattr(capture.sys.stdin,'isatty',lambda:True)
    def visible_prompt(*args,**kwargs):
        warnings.warn('Cannot disable echo',capture.getpass.GetPassWarning)
        raise AssertionError('Must abort before fallback input')
    monkeypatch.setattr(capture.getpass,'getpass',visible_prompt)
    with pytest.raises(ValueError,match='cannot hide input'):capture.capture()
    assert not (tmp_path/'.runtime/supabase-admin.env').exists()


def test_supabase_membership_admin_writes_are_scoped_versioned_and_audited(isolated_identity_db):
    f=isolated_identity_db;target=uuid.uuid4()
    with psycopg.connect(f['url']) as c:
        c.execute("INSERT INTO shield.memberships(tenant_id,user_id,site_id,role) VALUES(%s,%s,%s,'tenant_admin')",(f['tenant'],f['user'],f['site']))
        c.execute("INSERT INTO shield.users(id,tenant_id,identifier,display_name,password_hash) VALUES(%s,%s,'second@example.test','Second invite','supabase-managed')",(target,f['tenant']))
    with TestClient(main.app,raise_server_exceptions=False) as client:
        client.headers['Authorization']='Bearer '+f['token']
        session=client.get('/api/v1/session').json()['data']
        client.headers.update({'Origin':'http://testserver','X-CSRF-Token':session['csrf_token']})
        assert client.get('/api/v1/access',params={'site_id':str(f['site'])}).status_code==200
        body={'site_id':str(f['site']),'user_id':str(target),'role':'inspector','active':True,'expected_version':0,'reason':'Synthetic hosted-policy verification'}
        key=str(uuid.uuid4())
        for _ in range(2):
            response=client.post('/api/v1/access/memberships',json=body,headers={'Idempotency-Key':key})
            assert response.status_code==200,response.text
            assert response.json()['data']['version']==1
        assert client.post('/api/v1/access/memberships',json={**body,'site_id':str(uuid.uuid4())},headers={'Idempotency-Key':str(uuid.uuid4())}).status_code==403
        assert client.post('/api/v1/access/memberships',json={**body,'active':False},headers={'Idempotency-Key':key}).status_code==409
    with psycopg.connect(f['url']) as c:
        assert c.execute('SELECT count(*) FROM shield.membership_changes').fetchone()[0]==1
        assert c.execute("SELECT count(*) FROM shield.audit_events WHERE action='membership_granted'").fetchone()[0]==1
        c.execute(sql.SQL('SET ROLE {}').format(sql.Identifier(f['role'])))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):c.execute('DELETE FROM shield.membership_changes')

def test_enrolled_authenticator_requires_verified_aal2_for_writes(isolated_identity_db,monkeypatch):
    f=isolated_identity_db
    def provider(url,**kwargs):
        return httpx.Response(200,json={'id':str(f['auth']),'email_confirmed_at':'2026-12-04T00:00:00Z','factors':[{'id':str(uuid.uuid4()),'status':'verified','factor_type':'totp'}]})
    monkeypatch.setattr(supabase_auth.HTTP_CLIENT,'get',provider)
    client=TestClient(main.app);client.headers['Authorization']='Bearer '+token(f['auth'],f['session'],aal='aal1')
    session=client.get('/api/v1/session');assert session.status_code==200
    client.headers.update({'Origin':'http://testserver','X-CSRF-Token':session.json()['data']['csrf_token'],'Idempotency-Key':str(uuid.uuid4())})
    body={'client_report_id':str(uuid.uuid4()),'site_id':str(f['site']),'observed_at':'2026-12-05T00:00:00Z','landmark_text':'Synthetic MFA verified write'}
    assert client.post('/api/v1/reports',json=body).status_code==403
    client.headers['Authorization']='Bearer '+token(f['auth'],f['session'],aal='aal2')
    assert client.post('/api/v1/reports',json=body).status_code==201
    