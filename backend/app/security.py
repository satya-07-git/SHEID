import hashlib,hmac,json,os,secrets,time,uuid
from datetime import date,datetime,timedelta,timezone
from fastapi import HTTPException,Request
from fastapi.encoders import jsonable_encoder
from psycopg.types.json import Jsonb
from .db import transaction,one,rows
from . import supabase_auth
from .permissions import roles, OPERATIONAL_ROLES, assigned_task, permits
KEY=os.environ['MEDIA_SIGNING_KEY'].encode()
LOCAL=os.environ.get('SHIELD_LOCAL_DEMO')=='1'
ORIGINS={o.strip().rstrip('/') for o in os.environ.get('ALLOWED_ORIGINS','http://127.0.0.1:4180,http://localhost:4180,http://127.0.0.1:5173,http://localhost:5173,http://testserver').split(',') if o.strip()}
def check_origin(request:Request):
    origin=request.headers.get('origin','').strip().rstrip('/')
    if not origin or origin not in ORIGINS:fail(403,'Request origin is not allowed.')
def fail(code,detail):raise HTTPException(code,detail)
def ident():return str(uuid.uuid4())
def safe(x):return jsonable_encoder(x)
def utc_day_bounds(received_from:date|None,received_to:date|None)->tuple[datetime|None,datetime|None]:
    start=datetime(received_from.year,received_from.month,received_from.day,tzinfo=timezone.utc) if received_from else None
    end=datetime(received_to.year,received_to.month,received_to.day,tzinfo=timezone.utc)+timedelta(days=1) if received_to else None
    return start,end
def digest(x):return hashlib.sha256(json.dumps(safe(x),sort_keys=True,separators=(',',':')).encode()).hexdigest()
def actor(request:Request):
    identity=None
    if supabase_auth.AUTH_MODE == 'supabase':
        header=request.headers.get('authorization','')
        token=header[7:] if header.startswith('Bearer ') else request.cookies.get('shield_supabase_session','')
        # Never reserve a database connection while waiting on the identity provider.
        identity=supabase_auth.verified_identity(token)
    with transaction() as c:
        if identity is not None:
            # JWT logout/revocation is checked against the live session, not token expiry alone.
            c.execute("SELECT set_config('request.jwt.claims',%s,true)",(json.dumps({'sub':str(identity['user_id']),'session_id':str(identity['session_id'])}),))
            alive=one(c,'SELECT shield.identity_session_active(%s,%s) AS active',(identity['user_id'],identity['session_id']))
            if not alive or not alive['active']:fail(401,'This identity session has ended. Sign in again; saved work is retained.')
            u=one(c,'SELECT * FROM users WHERE auth_user_id=%s AND active',(identity['user_id'],))
            if not u:fail(403,'Access not configured. Ask your SHIELD coordinator to assign your account to a site.')
            u['csrf']=supabase_auth.csrf_for(identity['session_id'],KEY)
            # MFA enroll/challenge/verify in frontend/src/account-security.tsx calls Supabase Auth directly rather than /api/v1/*, so requiring aal2 here does not block an aal1 session from verifying.
            if identity.get('mfa_enrolled') and identity.get('aal')!='aal2' and ((request.method not in ('GET','HEAD','OPTIONS') and request.url.path!='/api/v1/session/logout') or request.url.path.startswith('/api/v1/exports')):fail(403,'Verify your authenticator in Account security before sending or exporting. Saved work is retained.')
            request.state.supabase_token=token
            request.state.supabase_expires=identity['expires']
        else:
            token=request.cookies.get('shield_session','')
            u=one(c,'SELECT u.*,s.csrf FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=%s AND s.expires_at>now() AND u.active',(hashlib.sha256(token.encode()).hexdigest(),))
            if not u:fail(401,'Sign in to send. Your local records are preserved.')
        c.execute("SELECT set_config('app.tenant_id',%s,true)",(str(u['tenant_id']),))
        u['memberships']=rows(c,'SELECT m.site_id,m.role FROM memberships m JOIN sites s ON s.id=m.site_id WHERE m.user_id=%s AND m.active AND s.active',(u['id'],))
        u['config_owner_sites']=[r['site_id'] for r in rows(c,'SELECT DISTINCT o.site_id FROM site_config_owners o JOIN sites s ON s.id=o.site_id JOIN memberships m ON m.user_id=o.user_id AND m.site_id=o.site_id AND m.active WHERE o.user_id=%s AND o.active AND s.active',(u['id'],))]
        u['export_sites']=[r['site_id'] for r in rows(c,"SELECT DISTINCT ON(site_id) site_id,active FROM site_export_grants WHERE user_id=%s ORDER BY site_id,version DESC",(u['id'],)) if r['active']]
    if request.method not in ('GET','HEAD','OPTIONS'):
        check_origin(request)
        if not secrets.compare_digest(request.headers.get('x-csrf-token',''),u['csrf']):fail(403,'Refresh the session before sending.')
    u['request']=request
    return u

def operational(u,site):return roles(u,site).intersection(OPERATIONAL_ROLES)
def require(u,site,allowed):
    if not roles(u,site).intersection(allowed):fail(403,'This action is outside your allowed site or role.')
def require_capability(u,site,capability):
    if not permits(u,site,capability):fail(403,'This action is outside your allowed site or role.')

def require_task(u,task):
    if not assigned_task(u,task):fail(403,'This task kind is not assigned to your current site role.')

def authorize_upload(c,u,asset):
    if asset['uploader_id']!=u['id']:fail(403,'Only this asset’s uploader can transfer or finalize it.')
    report=resource(c,'reports',asset['report_id'])
    if asset['purpose']=='source':
        require_capability(u,report['site_id'],'report.create')
    else:
        require_task(u,resource(c,'tasks',asset['task_id']))

def resource(c,table,id):
    # Table names are controlled internal literals, never request data.
    from psycopg import sql
    x=one(c,sql.SQL('SELECT * FROM {} WHERE id=%s').format(sql.Identifier(table)),(id,))
    if not x:fail(404,'This record is not available in your scope.')
    return x

def can_case(c,u,case):
    if 'reviewer' in roles(u,case['site_id']):return
    r=resource(c,'reports',case['primary_report_id'])
    if r['reporter_id']==u['id'] and operational(u,case['site_id']):return
    if any(assigned_task(u,t) for t in rows(c,'SELECT * FROM tasks WHERE case_id=%s AND assignee_id=%s',(case['id'],u['id']))):return
    fail(404,'This record is not available in your scope.')
def can_report(c,u,r):
    if r['reporter_id']==u['id'] and operational(u,r['site_id']):return
    case=one(c,'SELECT * FROM cases WHERE primary_report_id=%s',(r['id'],))
    if case:can_case(c,u,case);return
    fail(404,'This record is not available in your scope.')
def can_media(c,u,m,original=False):
    r=resource(c,'reports',m['report_id']);can_report(c,u,r)
    if original and m['uploader_id']!=u['id'] and 'reviewer' not in roles(u,r['site_id']):
        fail(403,'Original media is restricted to its uploader and authorized reviewers.')
    if m['purpose']=='source' or 'reviewer' in roles(u,r['site_id']):return
    task=resource(c,'tasks',m['task_id'])
    if assigned_task(u,task):return
    fail(403,'Task proof is restricted to its assigned staff and authorized reviewers.')
def event(c,u,case,kind,payload):
    c.execute('INSERT INTO case_events(id,tenant_id,case_id,actor_id,event_type,payload,version) VALUES(%s,%s,%s,%s,%s,%s,%s)',(ident(),u['tenant_id'],case['id'],u['id'],kind,Jsonb(safe(payload)),case['version']))
    c.execute('INSERT INTO audit_events(id,tenant_id,actor_id,action,resource_id,request_id) VALUES(%s,%s,%s,%s,%s,%s)',(ident(),u['tenant_id'],u['id'],kind,case['id'],getattr(u.get('request'),'state',None).request_id if u.get('request') else ident()))
    c.execute('INSERT INTO change_log(tenant_id,entity_id,kind) VALUES(%s,%s,%s)',(u['tenant_id'],case['id'],kind))
def lock_case(c,id,version):
    x=one(c,'SELECT * FROM cases WHERE id=%s FOR UPDATE',(id,))
    if not x:fail(404,'Case not available.')
    if x['version']!=version:fail(409,'A newer case version exists. Refresh and reconcile your saved intent.')
    return x

def advance(c,case,status,**values):
    case.update(status=status,version=case['version']+1,**values)
    c.execute('UPDATE cases SET status=%s,version=%s,visual_relevance=%s,disposition=%s,proof_actor_id=%s,closure_outcome=%s WHERE id=%s',(case['status'],case['version'],case.get('visual_relevance'),case.get('disposition'),case.get('proof_actor_id'),case.get('closure_outcome'),case['id']))
def command_replay(c,u,request,body):
    key=request.headers.get('idempotency-key','')
    try:uuid.UUID(key)
    except ValueError:fail(422,'A stable UUID Idempotency-Key is required.')
    old=one(c,'SELECT * FROM sync_operations WHERE tenant_id=%s AND actor_id=%s AND route=%s AND operation_id=%s',(u['tenant_id'],u['id'],request.url.path,key))
    if old:
        if old['payload_hash']!=digest(body):fail(409,'That operation ID was already used for different input.')
        return old['response']
    return None

def command(c,u,request,body,perform):
    key=request.headers.get('idempotency-key','')
    try:uuid.UUID(key)
    except ValueError:fail(422,'A stable UUID Idempotency-Key is required.')
    route=request.url.path;hash_=digest(body)
    c.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',(str(u['id'])+route+key,))
    old=one(c,'SELECT * FROM sync_operations WHERE tenant_id=%s AND actor_id=%s AND route=%s AND operation_id=%s',(u['tenant_id'],u['id'],route,key))
    if old:
        if old['payload_hash']!=hash_:fail(409,'That operation ID was already used for different input.')
        return old['response']
    result=safe(perform())
    c.execute('INSERT INTO sync_operations(tenant_id,actor_id,route,operation_id,payload_hash,response) VALUES(%s,%s,%s,%s,%s,%s)',(u['tenant_id'],u['id'],route,key,hash_,Jsonb(result)))
    return result

def signature(media_id,actor_id,expiry,kind):return hmac.new(KEY,f'{media_id}:{actor_id}:{expiry}:{kind}'.encode(),hashlib.sha256).hexdigest()
def signed_url(m,u,kind):
    expiry=int(time.time())+300
    return f'/api/v1/media/{m["id"]}/bytes?expires={expiry}&kind={kind}&signature={signature(m["id"],u["id"],expiry,kind)}'
def verify_url(request,m,u,kind):
    try:expiry=int(request.query_params['expires'])
    except (KeyError,ValueError):fail(403,'A fresh upload/download instruction is required.')
    sig=request.query_params.get('signature','')
    if expiry<int(time.time()) or expiry>int(time.time())+360 or not hmac.compare_digest(sig,signature(m['id'],u['id'],expiry,kind)):fail(403,'The private file link has expired or is invalid.')
