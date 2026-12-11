import copy,os,uuid
from urllib.parse import urlsplit
import pytest
from fastapi.testclient import TestClient
from backend.app.main import app
from backend.app import invitations,supabase_auth
from backend.app.configuration import DEFAULT
from backend.app.security import KEY
from test_m0 import login,post,admin,USER,SITE,TENANT

@pytest.fixture
def sandbox():
    if not urlsplit(os.environ['ADMIN_DATABASE_URL']).path.startswith('/shield_access_check_'):
        pytest.skip('P1 mutation checks require scripts/check_access.py disposable database.')
    yield

@pytest.fixture
def owner(sandbox):
    with admin() as c:c.execute('INSERT INTO site_config_owners(tenant_id,site_id,user_id) VALUES(%s,%s,%s) ON CONFLICT DO NOTHING',(TENANT,SITE,USER['admin']['id']))
    yield login('admin')
    with admin() as c:c.execute('DELETE FROM site_config_owners WHERE user_id=%s',(USER['admin']['id'],))


def test_configuration_proposal_owner_approval_immutable_history_and_old_revision(owner):
    route='/sites/'+str(SITE)+'/configuration'
    current=owner.get('/api/v1'+route).json()['data'];base=current['version']
    config=copy.deepcopy(DEFAULT);config['categories']=[{'code':'p1_custom','label':'Custom approved observation'}];config['action_types']=[{'code':'p1_action','label':'Approved custom action'}];config['inspection_due_hours']=12
    key=str(uuid.uuid4());body={'expected_version':base,'configuration':config,'reason':'Synthetic P1 configuration'}
    proposal=post(owner,route+'/proposals',body,key);assert post(owner,route+'/proposals',body,key)==proposal
    reporter=login('reporter')
    assert reporter.get('/api/v1/bootstrap?site_id='+str(SITE)).json()['data']['config_revision']==base
    assert login('reviewer').post('/api/v1'+route+'/'+str(proposal['version'])+'/publish',json={'expected_version':base,'reason':'Unauthorized'},headers={'Idempotency-Key':str(uuid.uuid4())}).status_code==403
    published=post(owner,route+'/'+str(proposal['version'])+'/publish',{'expected_version':base,'reason':'Site owner approval'})
    bootstrap=reporter.get('/api/v1/bootstrap?site_id='+str(SITE)).json()['data'];assert bootstrap['categories']==['p1_custom'];assert bootstrap['config_revision']==published['version']
    def report(category,revision=None):
        data={'client_report_id':str(uuid.uuid4()),'site_id':str(SITE),'observed_at':'2026-12-05T00:00:00Z','landmark_text':'SYNTHETIC P1 offline policy','category':category}
        if revision:data['config_revision']=revision
        return reporter.post('/api/v1/reports',json=data,headers={'Idempotency-Key':str(uuid.uuid4())})
    assert report('dust_event').status_code==201 # Original clients remain valid.
    custom_cid=str(uuid.uuid4())
    custom_payload={'client_report_id':custom_cid,'site_id':str(SITE),'observed_at':'2026-12-05T00:00:00Z','landmark_text':'SYNTHETIC P1 offline policy','category':'p1_custom','config_revision':published['version']}
    first_custom=reporter.post('/api/v1/reports',json=custom_payload,headers={'Idempotency-Key':str(uuid.uuid4())})
    assert first_custom.status_code==201
    assert report('p1_custom').status_code==422
    assert report('forged_category',published['version']).status_code==422
    assert owner.post('/api/v1'+route+'/proposals',json=body,headers={'Idempotency-Key':str(uuid.uuid4())}).status_code==409
    # Restore defaults via another genuine revision, retaining both old snapshots.
    current=published['version'];restore=post(owner,route+'/proposals',{'expected_version':current,'configuration':DEFAULT,'reason':'Restore synthetic test defaults'})
    post(owner,route+'/'+str(restore['version'])+'/publish',{'expected_version':current,'reason':'Owner approved restored defaults'})
    assert report('p1_custom',published['version']).status_code==201
    # Retrying an already-committed report with a new Idempotency-Key still replays its receipt.
    retry_custom=reporter.post('/api/v1/reports',json=custom_payload,headers={'Idempotency-Key':str(uuid.uuid4())})
    assert retry_custom.status_code==201 and retry_custom.json()['data']['report_id']==first_custom.json()['data']['report_id']


def test_admin_without_explicit_owner_cannot_publish_and_wrong_site_is_denied(sandbox):
    manager=login('admin');route='/sites/'+str(SITE)+'/configuration'
    current=manager.get('/api/v1'+route).json()['data']['version']
    draft=post(manager,route+'/proposals',{'expected_version':current,'configuration':DEFAULT,'reason':'Requires distinct ownership grant'})
    assert manager.post('/api/v1'+route+'/'+str(draft['version'])+'/publish',json={'expected_version':current,'reason':'No owner grant'},headers={'Idempotency-Key':str(uuid.uuid4())}).status_code==403
    assert login('reporter').get('/api/v1'+route).status_code==403
    assert manager.get('/api/v1/sites/'+str(uuid.uuid4())+'/configuration').status_code==403


def test_invitation_send_replay_verified_acceptance_and_no_metadata_grants(sandbox,monkeypatch):
    manager=login('admin');email='p1-'+uuid.uuid4().hex+'@example.invalid';provider=uuid.uuid4();calls=[]
    monkeypatch.setattr(invitations,'provider_invite',lambda recipient:(calls.append(recipient) or str(provider),'sent',None))
    body={'site_id':str(SITE),'email':email,'display_name':'Synthetic recipient','role':'contractor','reason':'Scoped invitation acceptance'}
    key=str(uuid.uuid4());created=post(manager,'/access/invitations',body,key,status=201)
    assert post(manager,'/access/invitations',body,key,status=201)['id']==created['id']
    send_key=str(uuid.uuid4());sent=post(manager,'/access/invitations/'+created['id']+'/send',{'expected_version':1,'reason':'Explicit initial delivery'},send_key)
    assert sent['status']=='sent'
    assert post(manager,'/access/invitations/'+created['id']+'/send',{'expected_version':1,'reason':'Explicit initial delivery'},send_key)['status']=='sent'
    assert calls==[email]
    identity={'email':email,'user_id':provider,'session_id':uuid.uuid4()}
    monkeypatch.setattr(invitations,'invitee',lambda request:identity)
    recipient=TestClient(app,raise_server_exceptions=False);recipient.headers['Origin']='http://testserver'
    assert recipient.post('/api/v1/invitations/accept').status_code==403
    recipient.headers['X-CSRF-Token']=supabase_auth.csrf_for(identity['session_id'],KEY)
    assert recipient.get('/api/v1/invitations/preview').json()['data']['role']=='contractor'
    assert recipient.post('/api/v1/invitations/accept').status_code==200
    assert recipient.post('/api/v1/invitations/accept').status_code==200
    with admin() as c:
        profile=c.execute('SELECT * FROM users WHERE identifier=%s',(email,)).fetchone()
        assert profile['auth_user_id']==provider
        assert c.execute('SELECT role FROM memberships WHERE user_id=%s',(profile['id'],)).fetchone()['role']=='contractor'
        assert c.execute('SELECT count(*) AS n FROM membership_changes WHERE user_id=%s',(profile['id'],)).fetchone()['n']==1


def test_revoked_or_wrong_recipient_invitation_cannot_be_claimed(sandbox,monkeypatch):
    manager=login('admin');email='p1-'+uuid.uuid4().hex+'@example.invalid';provider=uuid.uuid4()
    monkeypatch.setattr(invitations,'provider_invite',lambda email:(str(provider),'sent',None))
    created=post(manager,'/access/invitations',{'site_id':str(SITE),'email':email,'display_name':'Revoked recipient','role':'reporter','reason':'Synthetic revocation'},status=201)
    sent=post(manager,'/access/invitations/'+created['id']+'/send',{'expected_version':1,'reason':'Send once'})
    identity={'email':email,'user_id':uuid.uuid4(),'session_id':uuid.uuid4()};monkeypatch.setattr(invitations,'invitee',lambda request:identity)
    client=TestClient(app);assert client.get('/api/v1/invitations/preview').status_code==403
    post(manager,'/access/invitations/'+created['id']+'/revoke',{'expected_version':sent['version'],'reason':'Do not grant access'})
    identity['user_id']=provider
    assert client.get('/api/v1/invitations/preview').status_code==403
    assert login('reporter').post('/api/v1/access/invitations',json={'site_id':str(SITE),'email':email,'display_name':'X','role':'reviewer','reason':'Forged'},headers={'Idempotency-Key':str(uuid.uuid4())}).status_code==403
