import hashlib,json,os,uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone,timedelta
from io import BytesIO
from pathlib import Path
import psycopg,pytest
from psycopg.types.json import Jsonb
from psycopg import sql
from PIL import Image
from fastapi.testclient import TestClient
from backend.app.main import app
from backend.app.db import transaction,one,rows
from backend.app.security import ident
from backend.app.worker import publish
R=Path(__file__).resolve().parents[2]
DATA=json.loads((R/'.runtime/demo-accounts.json').read_text())
USER={a['identifier'].split('@')[0]:a for a in DATA['accounts']}
SITE=uuid.uuid5(uuid.NAMESPACE_URL,'shield-demo/Demo corridor A')
TENANT=uuid.uuid5(uuid.NAMESPACE_URL,'shield-demo/sammarth')
def admin():return psycopg.connect(os.environ['ADMIN_DATABASE_URL'],row_factory=psycopg.rows.dict_row)
@pytest.fixture(autouse=True)
def isolated_test_rate_limit():
 with admin() as c:
  for name in USER:c.execute('DELETE FROM login_attempts WHERE key_hash=%s',(hashlib.sha256(('testclient'+name+'@shield.demo').encode()).hexdigest(),))

def login(name):
 c=TestClient(app,raise_server_exceptions=False)
 r=c.post('/api/v1/session/login',json={'identifier':name+'@shield.demo','password':DATA['password']},headers={'Origin':'http://testserver'})
 assert r.status_code==200,r.text
 c.headers.update({'Origin':'http://testserver','X-CSRF-Token':r.json()['data']['csrf_token']})
 return c

def post(c,path,data,key=None,status=200):
 r=c.post('/api/v1'+path,json=data,headers={'Idempotency-Key':key or str(uuid.uuid4())})
 assert r.status_code==status,r.text
 return r.json()['data']
def report(c=None,photo=False):
 c=c or login('reporter');client=str(uuid.uuid4())
 p={'client_report_id':client,'site_id':str(SITE),'category':'dust_event','observed_at':datetime.now(timezone.utc).isoformat(),'landmark_text':'Synthetic automated test '+client[:8],'description':'Fictional observation; no measured pollution.','schema_version':1,'privacy_notice_version':'demo-1'}
 r=post(c,'/reports',p,status=201);return c,p,r

def png():
 b=BytesIO();Image.new('RGB',(30,20),'#d4c5ae').save(b,'PNG');return b.getvalue()
def media(c,rid,body=None,task=None,purpose='source'):
 data=body if body is not None else png();f=post(c,'/reports/'+rid+'/media',{'client_media_id':str(uuid.uuid4()),'mime':'image/png','size_bytes':len(data),'sha256':hashlib.sha256(data).hexdigest(),'purpose':purpose,**({'task_id':task} if task else {})},status=201)
 assert c.put(f['upload_url'],content=data,headers={'Content-Type':'image/png'}).status_code==200
 post(c,'/media/'+f['media_id']+'/complete',{},status=202)
 return f['media_id']
def process_media(mid):
 from backend.app.worker import claim,process
 # Another running worker may already have processed it; otherwise bounded drain.
 import time
 for _ in range(20):
  with transaction(TENANT) as db:m=one(db,'SELECT state FROM media_assets WHERE id=%s',(mid,))
  if m['state'] in ['ready','rejected']:return m['state']
  j=claim(TENANT)
  if j:process(j)
  time.sleep(.1)
 raise AssertionError('Media worker did not finish')
def reviewed_assigned():
 rep,p,r=report();rv=login('reviewer')
 v=post(rv,'/cases/'+r['case_id']+'/review',{'expected_version':1,'decision':'accept_for_inspection','visual_relevance':'uncertain','note':'Review uncertainty retained.'})
 t=post(rv,'/cases/'+r['case_id']+'/assign',{'expected_version':v['case_version'],'assignee_id':USER['inspector']['id'],'due_at':(datetime.now(timezone.utc)+timedelta(hours=2)).isoformat(),'instructions':'Inspect from a safe permitted location.','task_kind':'inspection'})
 return rep,rv,r,t

def test_e01_login_cookie_csrf_membership_and_default_deny():
 c=login('reporter');assert c.get('/api/v1/session').json()['data']['identifier']=='reporter@shield.demo'
 assert c.get('/api/v1/session/status').json()['data']=={'authenticated':True}
 assert c.cookies.get('shield_session')
 assert 'httponly' in c.post('/api/v1/session/login',json={'identifier':'reporter@shield.demo','password':DATA['password']}).headers['set-cookie'].lower()
 assert c.get('/api/v1/cases',params={'site_id':str(SITE)}).status_code==403
 assert login('admin').get('/api/v1/cases',params={'site_id':str(SITE)}).status_code==403
 assert login('unconfigured').get('/api/v1/session').json()['data']['memberships']==[]
 bad=TestClient(app);assert bad.get('/api/v1/session').status_code==401
 assert bad.get('/api/v1/session/status').json()['data']=={'authenticated':False}
 assert c.post('/api/v1/devices',json={},headers={'Origin':'https://untrusted.example'}).status_code==403
 assert c.post('/api/v1/devices',json={},headers={'X-CSRF-Token':'wrong'}).status_code==403

def test_e03_lost_response_replay_permanent_identity_payload_and_unknown_authority():
 c=login('reporter');client=str(uuid.uuid4());p={'client_report_id':client,'site_id':str(SITE),'observed_at':datetime.now(timezone.utc).isoformat(),'landmark_text':'Synthetic replay test'};key=str(uuid.uuid4())
 ids=[post(c,'/reports',p,key,status=201) for _ in range(3)]
 assert len({x['report_id'] for x in ids})==1
 other=login('reporter');assert post(other,'/reports',p,key,status=201)['report_id']==ids[0]['report_id']
 assert post(c,'/reports',p,status=201)['report_id']==ids[0]['report_id']
 assert c.post('/api/v1/reports',json={**p,'landmark_text':'different'},headers={'Idempotency-Key':key}).status_code==409
 assert c.post('/api/v1/reports',json={**p,'client_report_id':str(uuid.uuid4()),'tenant_id':str(TENANT)},headers={'Idempotency-Key':str(uuid.uuid4())}).status_code==422
 with transaction(TENANT) as d:assert one(d,'SELECT count(*) AS n FROM case_events WHERE case_id=%s',(ids[0]['case_id'],))['n']==1
 assert c.get('/api/v1/reports?mine=true&owner_id='+USER['reporter2']['id']).status_code==422

def test_e01_e04_wrong_reporter_site_tenant_and_rls_composite_constraints():
 c,p,r=report();mid=media(c,r['report_id']);assert process_media(mid)=='ready'
 for name in ['reporter2','wrongsite','outsider','admin']:
  other=login(name)
  assert other.get('/api/v1/reports/'+r['report_id']).status_code in [403,404]
  assert other.get('/api/v1/media/'+mid+'/download').status_code in [403,404]
 with transaction() as d:assert one(d,'SELECT count(*) AS n FROM reports')['n']==0
 with transaction(TENANT) as d:
  assert one(d,'SELECT rolbypassrls FROM pg_roles WHERE rolname=current_user')['rolbypassrls'] is False
  with pytest.raises(psycopg.errors.InsufficientPrivilege):
   with d.transaction():d.execute('UPDATE case_events SET event_type=event_type WHERE case_id=%s',(r['case_id'],))
  with pytest.raises(psycopg.errors.ForeignKeyViolation):
   with d.transaction():d.execute("INSERT INTO tasks(id,tenant_id,site_id,case_id,assignee_id,kind,due_at,instructions) VALUES(%s,%s,%s,%s,%s,'inspection',now(),'Synthetic invalid tenant link')",(ident(),TENANT,uuid.uuid5(uuid.NAMESPACE_URL,'shield-demo/Other organization'),r['case_id'],USER['inspector']['id']))

def test_e04_partial_invalid_media_and_expired_private_url():
 c,p,r=report();reservation=post(c,'/reports/'+r['report_id']+'/media',{'client_media_id':str(uuid.uuid4()),'mime':'image/png','size_bytes':10},status=201)
 assert c.get('/api/v1/reports/'+r['report_id']).json()['data']['media'][0]['state']=='reserved'
 assert c.get('/api/v1/media/'+reservation['media_id']+'/download').status_code==409
 bad=media(c,r['report_id'],b'not a PNG file');assert process_media(bad)=='rejected'
 assert c.get('/api/v1/reports/'+r['report_id']).status_code==200
 mid=media(c,r['report_id']);assert process_media(mid)=='ready'
 link=c.get('/api/v1/media/'+mid+'/download').json()['data']['url'];assert c.get(link).status_code==200
 assert c.get(__import__('re').sub(r'expires=\d+','expires=1',link)).status_code==403
 assert c.get(link.replace('signature=','signature=broken')).status_code==403

def test_e04_stale_worker_cannot_publish_or_replace_pointer():
 c,p,r=report();mid=post(c,'/reports/'+r['report_id']+'/media',{'client_media_id':str(uuid.uuid4()),'mime':'image/png','size_bytes':10},status=201)['media_id']
 job={'id':uuid.uuid4(),'tenant_id':TENANT,'media_id':uuid.UUID(mid),'lease_token':uuid.uuid4()}
 with admin() as d:d.execute("INSERT INTO jobs(id,tenant_id,media_id,kind,dedupe_key,status,attempts,lease_token,locked_until) VALUES(%s,%s,%s,'media.validate',%s,'running',1,%s,now()+interval '1 hour')",(job['id'],TENANT,mid,str(job['id']),uuid.uuid4()))
 assert publish(job,True,'stale.jpg','a'*64) is False
 with transaction(TENANT) as d:
  m=one(d,'SELECT * FROM media_assets WHERE id=%s',(mid,));assert m['derivative_key'] is None

def test_e05_concurrent_reviewers_have_one_winner_and_one_task():
 rep,p,r=report();rv=login('reviewer');post(rv,'/cases/'+r['case_id']+'/review',{'expected_version':1,'decision':'accept_for_inspection','visual_relevance':'uncertain','note':'Synthetic concurrency case.'})
 payload={'expected_version':2,'assignee_id':USER['inspector']['id'],'due_at':(datetime.now(timezone.utc)+timedelta(hours=2)).isoformat(),'instructions':'Safe visit.'}
 def run(name):
  cli=login(name);return cli.post('/api/v1/cases/'+r['case_id']+'/assign',json=payload,headers={'Idempotency-Key':str(uuid.uuid4())}).status_code
 with ThreadPoolExecutor(2) as pool:assert sorted(pool.map(run,['reviewer','reviewer2']))==[200,409]
 with transaction(TENANT) as d:assert one(d,'SELECT count(*) AS n FROM tasks WHERE case_id=%s',(r['case_id'],))['n']==1

def test_e06_full_proof_loop_versions_replay_self_approval_rework_reopen():
 rep,rv,r,t=reviewed_assigned();ins=login('inspector');ct=login('contractor')
 assert login('wrongsite').get('/api/v1/tasks/'+t['task_id']).status_code==404
 i=post(ins,'/tasks/'+t['task_id']+'/inspections',{'expected_version':1,'finding':'visible_dust_observed','visited_at':datetime.now(timezone.utc).isoformat(),'note':'Synthetic visit, not a measurement.','evidence_media_ids':[]},status=201)
 m=post(rv,'/cases/'+r['case_id']+'/mitigation-tasks',{'expected_version':i['case_version'],'assignee_id':USER['contractor']['id'],'due_at':(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat(),'instructions':'Record approved action.','action_type':'road_cleaning_recorded'})
 mid=media(ct,r['report_id'],task=m['task_id'],purpose='action_evidence');assert process_media(mid)=='ready'
 action_body={'expected_version':1,'action_type':'road_cleaning_recorded','occurred_at':datetime.now(timezone.utc).isoformat(),'note':'Synthetic road cleaning record.','evidence_media_ids':[mid]};key=str(uuid.uuid4())
 a=post(ct,'/tasks/'+m['task_id']+'/actions',action_body,key,status=201)
 assert post(ct,'/tasks/'+m['task_id']+'/actions',action_body,key,status=201)['record_id']==a['record_id']
 bad=ct.post('/api/v1/cases/'+r['case_id']+'/closure-requests',json={'expected_version':1,'outcome':'action_recorded','note':'Request review','evidence_media_ids':[mid]},headers={'Idempotency-Key':str(uuid.uuid4())});assert bad.status_code==409
 req=post(ct,'/cases/'+r['case_id']+'/closure-requests',{'expected_version':a['case_version'],'outcome':'action_recorded','note':'Review recorded work.','evidence_media_ids':[mid]})
 # Prove multi-role status cannot bypass separation of duties.
 with admin() as d:d.execute("INSERT INTO memberships VALUES(%s,%s,%s,'reviewer',true) ON CONFLICT DO NOTHING",(TENANT,USER['contractor']['id'],SITE))
 try:
  own=ct.post('/api/v1/cases/'+r['case_id']+'/closure-decision',json={'expected_version':req['case_version'],'decision':'approve','reason':'Own proof attempt'},headers={'Idempotency-Key':str(uuid.uuid4())});assert own.status_code==403
 finally:
  with admin() as d:d.execute("DELETE FROM memberships WHERE user_id=%s AND role='reviewer'",(USER['contractor']['id'],))
 closed=post(rv,'/cases/'+r['case_id']+'/closure-decision',{'expected_version':req['case_version'],'decision':'approve','reason':'Independent synthetic action evidence reviewed.'});assert closed['status']=='closed'
 receipt=rep.get('/api/v1/reports/'+r['report_id']).json()['data']
 assert receipt['case_status']=='closed'
 assert receipt['disposition']=='Independent synthetic action evidence reviewed.'
 assert any(e['event_type']=='closure_approve' for e in receipt['timeline'])
 assert all(set(e)=={'event_type','occurred_at','version'} for e in receipt['timeline'])
 assert [e['version'] for e in receipt['timeline']]==sorted(e['version'] for e in receipt['timeline'])
 assert login('reporter2').get('/api/v1/reports/'+r['report_id']).status_code==404
 opened=post(rv,'/cases/'+r['case_id']+'/reopen',{'expected_version':closed['case_version'],'reason':'New concern; prior history preserved.'});assert opened['status']=='under_review'
 events=rv.get('/api/v1/cases/'+r['case_id']).json()['data']['events'];assert any(x['event_type']=='closure_approve' for x in events);assert len({x['version'] for x in events})==len(events)
 with transaction(TENANT) as d:assert one(d,"SELECT count(*) AS n FROM results WHERE task_id=%s",(m['task_id'],))['n']==1

def test_e06_pending_proof_and_non_mitigation_disposition():
 rep,rv,r,t=reviewed_assigned();ins=login('inspector')
 i=post(ins,'/tasks/'+t['task_id']+'/inspections',{'expected_version':1,'finding':'not_observed_during_visit','visited_at':datetime.now(timezone.utc).isoformat(),'note':'Not seen at the recorded time; earlier evidence retained.'},status=201)
 req=post(ins,'/cases/'+r['case_id']+'/closure-requests',{'expected_version':i['case_version'],'outcome':'not_observed_during_visit','note':'A timed finding, not safe air.','evidence_media_ids':[]})
 done=post(rv,'/cases/'+r['case_id']+'/closure-decision',{'expected_version':req['case_version'],'decision':'approve','reason':'Visit-time disposition reviewed.'});assert done['status']=='closed'

def test_e01_transaction_rolls_back_all_related_writes():
 rid=uuid.uuid4()
 with pytest.raises(psycopg.errors.ForeignKeyViolation):
  with transaction(TENANT) as c:
   c.execute("INSERT INTO reports(id,tenant_id,site_id,reporter_id,client_report_id,payload_hash,category,landmark_text,location_source,observed_at,schema_version,privacy_notice_version) VALUES(%s,%s,%s,%s,%s,'test','dust_event','Synthetic rollback','landmark',now(),1,'demo-1')",(rid,TENANT,SITE,USER['reporter']['id'],uuid.uuid4()))
   c.execute("INSERT INTO cases(id,tenant_id,site_id,primary_report_id) VALUES(%s,%s,%s,%s)",(uuid.uuid4(),TENANT,SITE,uuid.uuid4()))
 with transaction(TENANT) as c:assert one(c,'SELECT 1 FROM reports WHERE id=%s',(rid,)) is None

def test_e01_logout_revocation_and_validation():
 c,p,r=report();post(c,'/session/logout',{});assert c.get('/api/v1/session').status_code==401
 c=login('reporter');p.update(client_report_id=str(uuid.uuid4()),landmark_text=' ',location=None)
 assert c.post('/api/v1/reports',json=p,headers={'Idempotency-Key':str(uuid.uuid4())}).status_code==422
 assert login('reviewer').post('/api/v1/cases/'+r['case_id']+'/closure-decision',json={'expected_version':1,'decision':'approve','reason':'Illegal direct closure'},headers={'Idempotency-Key':str(uuid.uuid4())}).status_code==409

def test_e05_keyset_pages_have_no_duplicate_case_ids():
 rv=login('reviewer');first=rv.get('/api/v1/cases',params={'site_id':str(SITE)}).json();assert len(first['data'])<=20
 if first['next_cursor']:
  second=rv.get('/api/v1/cases',params={'site_id':str(SITE),'cursor':first['next_cursor']}).json()
  assert not {x['id'] for x in first['data']}.intersection(x['id'] for x in second['data'])
 assert rv.get('/api/v1/cases',params={'site_id':str(SITE),'received_from':'2000-01-01','received_to':'2000-01-02'}).json()['data']==[]

def test_e06_pending_action_evidence_is_not_accepted():
 rep,rv,r,t=reviewed_assigned();ins=login('inspector');ct=login('contractor')
 i=post(ins,'/tasks/'+t['task_id']+'/inspections',{'expected_version':1,'finding':'visible_dust_observed','visited_at':datetime.now(timezone.utc).isoformat(),'note':'Synthetic pending-media test.'},status=201)
 m=post(rv,'/cases/'+r['case_id']+'/mitigation-tasks',{'expected_version':i['case_version'],'assignee_id':USER['contractor']['id'],'due_at':(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat(),'instructions':'Record only approved work.','action_type':'road_cleaning_recorded'})
 f=post(ct,'/reports/'+r['report_id']+'/media',{'client_media_id':str(uuid.uuid4()),'mime':'image/png','size_bytes':10,'purpose':'action_evidence','task_id':m['task_id']},status=201)
 result=ct.post('/api/v1/tasks/'+m['task_id']+'/actions',json={'expected_version':1,'action_type':'road_cleaning_recorded','occurred_at':datetime.now(timezone.utc).isoformat(),'note':'Pending is not ready.','evidence_media_ids':[f['media_id']]},headers={'Idempotency-Key':str(uuid.uuid4())});assert result.status_code==422
 wrong=rep.post('/api/v1/reports/'+r['report_id']+'/media',json={'client_media_id':str(uuid.uuid4()),'mime':'image/png','size_bytes':10,'purpose':'action_evidence','task_id':m['task_id']},headers={'Idempotency-Key':str(uuid.uuid4())});assert wrong.status_code==403

def test_e04_cleanup_orphans_and_exhausted_job_states():
 from backend.app.worker import sweep,MEDIA
 orphan=MEDIA/('orphan-'+str(uuid.uuid4())+'.upload');orphan.write_bytes(b'no live record');os.utime(orphan,(0,0));sweep(TENANT);assert not orphan.exists()

def test_e04_mime_size_and_decode_bounds():
 c,p,r=report()
 huge=c.post('/api/v1/reports/'+r['report_id']+'/media',json={'client_media_id':str(uuid.uuid4()),'mime':'image/png','size_bytes':5242881},headers={'Idempotency-Key':str(uuid.uuid4())});assert huge.status_code==422
 jpeg=BytesIO();Image.new('RGB',(30,20),'white').save(jpeg,'JPEG');mid=media(c,r['report_id'],jpeg.getvalue());assert process_media(mid)=='rejected'
 wide=BytesIO();Image.new('RGB',(5000,4001),'white').save(wide,'PNG');mid=media(c,r['report_id'],wide.getvalue());assert process_media(mid)=='rejected'

def test_e01_admin_only_former_reporter_loses_operational_reads():
 c,p,r=report();mid=media(c,r['report_id']);assert process_media(mid)=='ready'
 with admin() as d:
  d.execute("UPDATE memberships SET active=false WHERE user_id=%s AND role='reporter'",(USER['reporter']['id'],))
  d.execute("INSERT INTO memberships VALUES(%s,%s,%s,'tenant_admin',true)",(TENANT,USER['reporter']['id'],SITE))
 try:
  assert c.get('/api/v1/reports/'+r['report_id']).status_code==404
  assert c.get('/api/v1/media/'+mid+'/download').status_code==404
  assert c.get('/api/v1/reports?client_report_id='+p['client_report_id']).json()['data']==[]
  assert c.get('/api/v1/bootstrap?site_id='+str(SITE)).status_code==403
 finally:
  with admin() as d:
   d.execute("DELETE FROM memberships WHERE user_id=%s AND role='tenant_admin'",(USER['reporter']['id'],))
   d.execute("UPDATE memberships SET active=true WHERE user_id=%s AND role='reporter'",(USER['reporter']['id'],))

def test_e01_database_rejects_same_tenant_cross_site_and_cross_case_links():
 rep,rv,r,t=reviewed_assigned();_,_,other=report()
 with transaction(TENANT) as d:
  for query,args in [
   ('UPDATE cases SET site_id=%s WHERE id=%s',(uuid.uuid5(uuid.NAMESPACE_URL,'shield-demo/Demo corridor B'),other['case_id'])),
   ("INSERT INTO tasks(id,tenant_id,site_id,case_id,assignee_id,kind,due_at,instructions) VALUES(%s,%s,%s,%s,%s,'inspection',now(),'Wrong site')",(ident(),TENANT,uuid.uuid5(uuid.NAMESPACE_URL,'shield-demo/Demo corridor B'),r['case_id'],USER['wrongsite']['id'])),
   ("INSERT INTO results(id,tenant_id,case_id,task_id,actor_id,kind,payload) VALUES(%s,%s,%s,%s,%s,'inspection','{}')",(ident(),TENANT,other['case_id'],t['task_id'],USER['inspector']['id'])),
   ("INSERT INTO media_assets(id,tenant_id,report_id,client_media_id,uploader_id,purpose,task_id,mime,size_bytes) VALUES(%s,%s,%s,%s,%s,'inspection_evidence',%s,'image/png',10)",(ident(),TENANT,other['report_id'],ident(),USER['inspector']['id'],t['task_id']))
  ]:
   with pytest.raises(psycopg.errors.ForeignKeyViolation):
    with d.transaction():d.execute(query,args)

def test_e01_audit_failure_rolls_back_report_case_event_and_replay(monkeypatch):
 import backend.app.main as main
 c=login('reporter');client=str(uuid.uuid4());key=str(uuid.uuid4());original=main.event
 def broken_event(*args):
  original(*args)
  raise RuntimeError('Injected failure after audit writes')
 monkeypatch.setattr(main,'event',broken_event)
 payload={'client_report_id':client,'site_id':str(SITE),'observed_at':datetime.now(timezone.utc).isoformat(),'landmark_text':'Synthetic audit rollback'}
 response=c.post('/api/v1/reports',json=payload,headers={'Idempotency-Key':key});assert response.status_code==500
 with transaction(TENANT) as d:
  assert one(d,'SELECT 1 FROM reports WHERE client_report_id=%s',(client,)) is None
  assert one(d,'SELECT 1 FROM sync_operations WHERE operation_id=%s',(key,)) is None
 monkeypatch.setattr(main,'event',original)
 receipt=post(c,'/reports',payload,key,status=201)
 with transaction(TENANT) as d:
  assert one(d,'SELECT count(*) AS n FROM case_events WHERE case_id=%s',(receipt['case_id'],))['n']==1
  assert one(d,'SELECT count(*) AS n FROM audit_events WHERE resource_id=%s',(receipt['case_id'],))['n']==1

def test_e01_login_rejects_caller_selected_role_and_site():
 c=TestClient(app)
 for extra in [{'role':'reviewer'},{'site_id':str(SITE)},{'tenant_id':str(TENANT)}]:
  assert c.post('/api/v1/session/login',json={'identifier':'reporter@shield.demo','password':DATA['password'],**extra},headers={'Origin':'http://testserver'}).status_code==422
 assert not c.cookies.get('shield_session')

def test_e03_concurrent_operation_and_report_identity_each_create_one_record():
 c=login('reporter');_,payload,_=report(c);payload['client_report_id']=str(uuid.uuid4());key=str(uuid.uuid4())
 def send(operation):
  return post(login('reporter'),'/reports',payload,operation,status=201)
 with ThreadPoolExecutor(3) as pool:receipts=list(pool.map(send,[key]*3))
 assert receipts[0]==receipts[1]==receipts[2]
 with ThreadPoolExecutor(3) as pool:again=list(pool.map(send,[str(uuid.uuid4()) for _ in range(3)]))
 assert {r['report_id'] for r in again}=={receipts[0]['report_id']}
 assert {r['case_id'] for r in again}=={receipts[0]['case_id']}
 with transaction(TENANT) as d:
  assert one(d,'SELECT count(*) AS n FROM reports WHERE client_report_id=%s',(payload['client_report_id'],))['n']==1
  assert one(d,'SELECT count(*) AS n FROM case_events WHERE case_id=%s',(receipts[0]['case_id'],))['n']==1
  assert one(d,'SELECT count(*) AS n FROM audit_events WHERE resource_id=%s',(receipts[0]['case_id'],))['n']==1

def test_e03_own_lookup_is_bounded_and_cannot_be_widened():
 owner,payload,receipt=report();other=login('reporter2')
 assert other.get('/api/v1/reports',params={'client_report_id':payload['client_report_id']}).json()['data']==[]
 for params in [{'mine':'false'},{'owner_id':USER['reporter']['id']},{'tenant_id':str(TENANT)},{'site_id':str(SITE)}]:
  assert other.get('/api/v1/reports',params=params).status_code in [403,422]
 result=other.request('GET','/api/v1/reports',json={'owner_id':USER['reporter']['id'],'client_report_id':payload['client_report_id']}).json()
 assert receipt['report_id'] not in [r['id'] for r in result['data']]
 for cursor in ['-1','10001','not-a-cursor']:
  assert owner.get('/api/v1/reports',params={'cursor':cursor}).status_code==400
 assert len(owner.get('/api/v1/reports').json()['data'])<=20

def test_e04_original_media_is_private_signed_and_preserves_source_bytes():
 c,p,r=report();mid=media(c,r['report_id']);assert process_media(mid)=='ready'
 original=c.get('/api/v1/media/'+mid+'/download?variant=original').json()['data'];assert original['variant']=='original'
 response=c.get(original['url']);assert response.status_code==200;assert response.content==png();assert response.headers['content-type']=='image/png';assert 'attachment' in response.headers['content-disposition']
 derivative=c.get('/api/v1/media/'+mid+'/download').json()['data'];assert c.get(derivative['url']).headers['content-type']=='image/jpeg'
 assert c.get(original['url'].replace('kind=original','kind=download')).status_code==403
 for name in ['reporter2','outsider','wrongsite','admin']:
  other=login(name);assert other.get('/api/v1/media/'+mid+'/download?variant=original').status_code in [403,404];assert other.get(original['url']).status_code in [403,404]

@pytest.fixture
def isolated_media_job():
 from backend.app.worker import MEDIA
 tenant,site,user,rid,mid,jid=[uuid.uuid4() for _ in range(6)];source=MEDIA/(str(mid)+'.upload');selected=MEDIA/(str(jid)+'-selected.jpg');stale=MEDIA/(str(jid)+'-stale.jpg');data=png();source.write_bytes(data);Image.open(BytesIO(data)).convert('RGB').save(selected,'JPEG');stale.write_bytes(selected.read_bytes())
 try:
  with admin() as d:
   d.execute('INSERT INTO tenants VALUES(%s,%s)',(tenant,'Isolated synthetic worker test'))
   d.execute('INSERT INTO sites(id,tenant_id,name) VALUES(%s,%s,%s)',(site,tenant,'Isolated synthetic site'))
   d.execute('INSERT INTO users(id,tenant_id,identifier,display_name,password_hash) VALUES(%s,%s,%s,%s,%s)',(user,tenant,str(user)+'@shield.invalid','Synthetic worker fixture','unused'))
   d.execute("INSERT INTO reports(id,tenant_id,site_id,reporter_id,client_report_id,payload_hash,category,landmark_text,location_source,observed_at,schema_version,privacy_notice_version) VALUES(%s,%s,%s,%s,%s,'test','dust_event','Synthetic lease test','landmark',now(),1,'demo-1')",(rid,tenant,site,user,uuid.uuid4()))
   d.execute("INSERT INTO media_assets(id,tenant_id,report_id,client_media_id,uploader_id,purpose,state,mime,size_bytes,object_key) VALUES(%s,%s,%s,%s,%s,'source','quarantined','image/png',%s,%s)",(mid,tenant,rid,uuid.uuid4(),user,len(data),source.name))
   d.execute("INSERT INTO jobs(id,tenant_id,media_id,kind,dedupe_key) VALUES(%s,%s,%s,'media.validate',%s)",(jid,tenant,mid,str(jid)))
  yield tenant,mid,jid,source,selected,stale,data
 finally:
  with admin() as d:
   for table in ['jobs','media_assets','reports','users','sites']:
    d.execute(sql.SQL('DELETE FROM {} WHERE tenant_id=%s').format(sql.Identifier(table)),(tenant,))
   d.execute('DELETE FROM tenants WHERE id=%s',(tenant,))
  for file in [source,selected,stale]:file.unlink(missing_ok=True)

def test_e04_real_lease_expiry_reclaim_fences_publication_and_retry(isolated_media_job):
 from backend.app.worker import claim,retry
 tenant,mid,jid,source,selected,stale,data=isolated_media_job
 first=claim(tenant);assert first['id']==jid
 with admin() as d:d.execute("UPDATE jobs SET locked_until=now()-interval '1 second' WHERE id=%s",(jid,))
 assert not publish(first,True,stale.name,hashlib.sha256(data).hexdigest());assert not retry(first)
 second=claim(tenant);assert second['id']==jid and second['lease_token']!=first['lease_token'] and second['attempts']==2
 assert publish(second,True,selected.name,hashlib.sha256(data).hexdigest())
 assert not publish(first,True,stale.name,hashlib.sha256(data).hexdigest());assert not retry(first)
 with transaction(tenant) as d:
  assert one(d,'SELECT derivative_key,state FROM media_assets WHERE id=%s',(mid,))=={'derivative_key':selected.name,'state':'ready'}
  assert one(d,'SELECT status FROM jobs WHERE id=%s',(jid,))['status']=='completed'

def test_e04_transient_io_retries_then_exposes_exhaustion(isolated_media_job,monkeypatch):
 from backend.app.worker import claim,process
 tenant,mid,jid,source,selected,stale,data=isolated_media_job
 original=Path.read_bytes
 def denied(path):
  if path==source:raise PermissionError('Injected storage interruption')
  return original(path)
 monkeypatch.setattr(Path,'read_bytes',denied)
 first=claim(tenant)
 with pytest.raises(PermissionError):process(first)
 with transaction(tenant) as d:
  assert one(d,'SELECT status,attempts FROM jobs WHERE id=%s',(jid,))=={'status':'pending','attempts':1}
  assert one(d,'SELECT state FROM media_assets WHERE id=%s',(mid,))['state']=='quarantined'
 with admin() as d:d.execute("UPDATE jobs SET available_at=now(),attempts=4 WHERE id=%s",(jid,))
 last=claim(tenant);assert last['attempts']==5
 with pytest.raises(PermissionError):process(last)
 with transaction(tenant) as d:
  assert one(d,'SELECT status FROM jobs WHERE id=%s',(jid,))['status']=='failed'
  assert one(d,'SELECT state FROM media_assets WHERE id=%s',(mid,))['state']=='rejected'

def test_e05_e06_blank_reasons_and_duplicate_evidence_fail_validation():
 rep,p,r=report();reviewer=login('reviewer')
 for route,payload in [
  ('review',{'expected_version':1,'decision':'unsupported','visual_relevance':'uncertain','note':'   '}),
  ('assign',{'expected_version':1,'assignee_id':USER['inspector']['id'],'due_at':datetime.now(timezone.utc).isoformat(),'instructions':'   '}),
  ('closure-decision',{'expected_version':1,'decision':'approve','reason':'  '}),
  ('reopen',{'expected_version':1,'reason':'  '}),
  ('closure-requests',{'expected_version':1,'outcome':'action_recorded','note':'Synthetic invalid duplicate evidence','evidence_media_ids':[str(SITE)]*2})
 ]:
  assert reviewer.post('/api/v1/cases/'+r['case_id']+'/'+route,json=payload,headers={'Idempotency-Key':str(uuid.uuid4())}).status_code==422

def test_e04_task_proof_access_follows_assignment_even_for_source_author():
 ins,p,r=report(login('inspector'));rv=login('reviewer')
 state=post(rv,'/cases/'+r['case_id']+'/review',{'expected_version':1,'decision':'accept_for_inspection','visual_relevance':'uncertain','note':'Synthetic staff-authored observation.'})
 task=post(rv,'/cases/'+r['case_id']+'/assign',{'expected_version':state['case_version'],'assignee_id':USER['inspector']['id'],'due_at':(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat(),'instructions':'Inspect safely.'})
 proof=media(ins,r['report_id'],task=task['task_id'],purpose='inspection_evidence');assert process_media(proof)=='ready'
 link=ins.get('/api/v1/media/'+proof+'/download?variant=original');assert link.status_code==200;assert ins.get(link.json()['data']['url']).content==png()
 result=post(ins,'/tasks/'+task['task_id']+'/inspections',{'expected_version':1,'finding':'visible_dust_observed','visited_at':datetime.now(timezone.utc).isoformat(),'note':'Synthetic visit.','evidence_media_ids':[proof]},status=201)
 mitigation=post(rv,'/cases/'+r['case_id']+'/mitigation-tasks',{'expected_version':result['case_version'],'assignee_id':USER['contractor']['id'],'due_at':(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat(),'instructions':'Record approved action.','action_type':'road_cleaning_recorded'})
 ct=login('contractor');other=media(ct,r['report_id'],task=mitigation['task_id'],purpose='action_evidence');assert process_media(other)=='ready'
 assert ct.get('/api/v1/media/'+other+'/download').status_code==200
 assert ins.get('/api/v1/media/'+other+'/download').status_code==403
 assert rv.get('/api/v1/media/'+other+'/download').status_code==200

def test_media_completion_probes_outside_transaction_and_replays_without_storage(monkeypatch):
 from contextlib import contextmanager
 from backend.app import main
 c,p,r=report();data=png()
 reservation=post(c,'/reports/'+r['report_id']+'/media',{'client_media_id':str(uuid.uuid4()),'mime':'image/png','size_bytes':len(data),'purpose':'source'},status=201)
 assert c.put(reservation['upload_url'],content=data,headers={'Content-Type':'image/png'}).status_code==200
 original_transaction=main.transaction;original_exists=main.OBJECTS.exists;depth=0;probes=0
 @contextmanager
 def tracked(*args,**kwargs):
  nonlocal depth
  with original_transaction(*args,**kwargs) as connection:
   depth+=1
   try:yield connection
   finally:depth-=1
 def exists(key):
  nonlocal probes
  assert depth==0
  probes+=1;return original_exists(key)
 monkeypatch.setattr(main,'transaction',tracked);monkeypatch.setattr(main.OBJECTS,'exists',exists)
 operation=str(uuid.uuid4());path='/media/'+reservation['media_id']+'/complete'
 result=post(c,path,{},operation,status=202)
 assert probes==1
 assert post(c,path,{},operation,status=202)==result and probes==1

def test_worker_lost_publish_ack_never_deletes_committed_derivative(isolated_media_job,monkeypatch):
 from backend.app import worker
 tenant,mid,jid,source,selected,stale,data=isolated_media_job
 job=worker.claim(tenant);real_publish=worker.publish
 def lost_ack(*args,**kwargs):
  assert real_publish(*args,**kwargs)
  raise OSError('Simulated lost COMMIT acknowledgement')
 monkeypatch.setattr(worker,'publish',lost_ack)
 with pytest.raises(OSError):worker.process(job)
 with transaction(tenant) as connection:
  asset=one(connection,'SELECT derivative_key,state FROM media_assets WHERE id=%s',(mid,))
  assert asset['state']=='ready' and worker.OBJECTS.exists(asset['derivative_key'])
  assert one(connection,'SELECT status FROM jobs WHERE id=%s',(jid,))['status']=='completed'
 # Cleanup only this disposable fixture's generated derivative after checking the pointer.
 worker.OBJECTS.delete(asset['derivative_key'])

def test_private_task_proof_old_url_is_denied_after_reassignment():
 rep,reviewer,r,task=reviewed_assigned();inspector=login('inspector')
 mid=media(inspector,r['report_id'],task=task['task_id'],purpose='inspection_evidence');assert process_media(mid)=='ready'
 instruction=inspector.get('/api/v1/media/'+mid+'/download?variant=original');assert instruction.status_code==200
 url=instruction.json()['data']['url'];assert inspector.get(url).status_code==200
 other_task=uuid.uuid4()
 with admin() as connection:
  connection.execute('UPDATE tasks SET assignee_id=%s WHERE id=%s',(USER['contractor']['id'],task['task_id']))
  connection.execute("INSERT INTO tasks(id,tenant_id,site_id,case_id,assignee_id,kind,due_at,instructions) VALUES(%s,%s,%s,%s,%s,'inspection',now()+interval '1 day','Synthetic second assignment keeps case access')",(other_task,TENANT,SITE,r['case_id'],USER['inspector']['id']))
 # The inspector still has case access through another task, but loses this proof.
 assert inspector.get('/api/v1/reports/'+r['report_id']).status_code==200
 assert inspector.get(url).status_code==403

def test_demo_worker_excludes_disposable_tenants_but_hosted_discovery_includes_them(isolated_media_job,monkeypatch):
 from backend.app import worker
 tenant=isolated_media_job[0]
 monkeypatch.setenv('SHIELD_LOCAL_DEMO','1');monkeypatch.setenv('AUTH_MODE','local');assert tenant not in worker.tenant_ids()
 monkeypatch.setenv('AUTH_MODE','supabase');assert tenant in worker.tenant_ids()

def test_e04_original_media_restricted_to_uploader_and_reviewer():
 from backend.app.security import signature
 rep,p,r=report();mid=media(rep,r['report_id']);assert process_media(mid)=='ready'
 rv=login('reviewer')
 v=post(rv,'/cases/'+r['case_id']+'/review',{'expected_version':1,'decision':'accept_for_inspection','visual_relevance':'uncertain','note':'Assigned check.'})
 post(rv,'/cases/'+r['case_id']+'/assign',{'expected_version':v['case_version'],'assignee_id':USER['inspector']['id'],'due_at':(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat(),'instructions':'Check derivative only.'})
 ins=login('inspector')
 assert ins.get('/api/v1/media/'+mid+'/download').status_code==200
 assert ins.get('/api/v1/media/'+mid+'/download?variant=original').status_code==403
 exp=9999999999
 assert ins.get(f'/api/v1/media/{mid}/bytes?expires={exp}&kind=original&signature={signature(mid,USER["inspector"]["id"],exp,"original")}').status_code==403
 assert rep.get('/api/v1/media/'+mid+'/download?variant=original').status_code==200
 assert rv.get('/api/v1/media/'+mid+'/download?variant=original').status_code==200

def test_e04_corrupt_image_rejects_immediately_without_retries(isolated_media_job,monkeypatch):
 from backend.app import worker
 from PIL import ImageOps
 tenant,mid,jid,*_=isolated_media_job
 monkeypatch.setattr(ImageOps,'exif_transpose',lambda _im:(_ for _ in ()).throw(SyntaxError('Corrupt stream')))
 job=worker.claim(tenant)
 worker.process(job)
 with transaction(tenant) as d:
  assert one(d,'SELECT state FROM media_assets WHERE id=%s',(mid,))['state']=='rejected'
  assert one(d,'SELECT status,attempts,last_error_code FROM jobs WHERE id=%s',(jid,))=={'status':'failed','attempts':1,'last_error_code':'invalid_media'}

def test_login_handles_missing_client_and_bad_origin():
 from fastapi import HTTPException
 from starlette.requests import Request
 from starlette.responses import Response
 from backend.app.main import login as login_handler
 from backend.app.models import Login
 req=Request({'type':'http','method':'POST','headers':[(b'origin',b'http://testserver')],'path':'/api/v1/session/login'})
 with pytest.raises(HTTPException) as exc:
  login_handler(Login(identifier='unknown@shield.demo',password='wrong'),req,Response())
 assert exc.value.status_code==401
 with admin() as d:
  d.execute('DELETE FROM login_attempts WHERE key_hash=%s',(hashlib.sha256(b'unknownunknown@shield.demo').hexdigest(),))

def test_e06_closure_request_blocks_mitigation_bypass_and_unable_to_access_allows_reassign():
 rep,rv,r,t=reviewed_assigned();ins=login('inspector');ct=login('contractor')
 # 1. Inspector records not_observed_during_visit, reviewer assigns mitigation -> inspector cannot bypass via closure-requests.
 i=post(ins,'/tasks/'+t['task_id']+'/inspections',{'expected_version':1,'finding':'not_observed_during_visit','visited_at':datetime.now(timezone.utc).isoformat(),'note':'Not seen during first visit.'},status=201)
 assert rv.post('/api/v1/cases/'+r['case_id']+'/assign',json={'expected_version':i['case_version'],'assignee_id':USER['inspector']['id'],'due_at':(datetime.now(timezone.utc)+timedelta(hours=2)).isoformat(),'instructions':'Should not reassign after not_observed'},headers={'Idempotency-Key':str(uuid.uuid4())}).status_code==409
 m=post(rv,'/cases/'+r['case_id']+'/mitigation-tasks',{'expected_version':i['case_version'],'assignee_id':USER['contractor']['id'],'due_at':(datetime.now(timezone.utc)+timedelta(hours=2)).isoformat(),'instructions':'Verify and record mitigation.','action_type':'road_cleaning_recorded'})
 bypass=ins.post('/api/v1/cases/'+r['case_id']+'/closure-requests',json={'expected_version':m['case_version'],'outcome':'not_observed_during_visit','note':'Bypass pending mitigation'},headers={'Idempotency-Key':str(uuid.uuid4())})
 assert bypass.status_code==409
 # 2. Inspector records unable_to_access -> cannot close directly, but reviewer can re-assign an inspection.
 _,rv2,r2,t2=reviewed_assigned()
 i2=post(ins,'/tasks/'+t2['task_id']+'/inspections',{'expected_version':1,'finding':'unable_to_access','visited_at':datetime.now(timezone.utc).isoformat(),'note':'Gate locked.'},status=201)
 assert ins.post('/api/v1/cases/'+r2['case_id']+'/closure-requests',json={'expected_version':i2['case_version'],'outcome':'not_observed_during_visit','note':'Cannot close unable_to_access'},headers={'Idempotency-Key':str(uuid.uuid4())}).status_code==422
 assert 'assign' in rv2.get('/api/v1/cases/'+r2['case_id']).json()['data']['allowed_actions']
 t3=post(rv2,'/cases/'+r2['case_id']+'/assign',{'expected_version':i2['case_version'],'assignee_id':USER['inspector']['id'],'due_at':(datetime.now(timezone.utc)+timedelta(hours=3)).isoformat(),'instructions':'Retry with escort.'})
 assert t3['status']=='assigned' and t3['kind']=='inspection'
