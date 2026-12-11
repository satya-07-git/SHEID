"""RBAC regression: real requests, real RLS, role changes and existing-session revocation."""
import uuid
import pytest
from backend.app.permissions import ROLE_CAPABILITIES, capabilities, assigned_task, case_actions, task_actions, default_route
from test_m0 import login, report, post, admin, USER, SITE, TENANT, reviewed_assigned, png


def actor(*memberships, id='actor'):
    return {'id':id,'memberships':[{'site_id':site,'role':role} for site,role in memberships]}

@pytest.mark.parametrize('role,route', [('reporter','/app/report'),('inspector','/app/tasks'),('contractor','/app/tasks'),('reviewer','/console/review'),('tenant_admin','/console/access'),('unknown','/app')])
def test_role_destinations_and_no_implicit_admin_authority(role,route):
    user=actor(('A',role))
    assert default_route(user)==route
    if role in ('tenant_admin','unknown'):
        assert 'case.review' not in capabilities(user,'A')
        assert 'report.create' not in capabilities(user,'A')
    assert capabilities(user,'B')==set()


def test_mixed_roles_are_site_bound_and_task_kind_bound():
    user=actor(('A','reviewer'),('B','contractor'))
    assert 'case.review' not in capabilities(user,'B')
    task={'site_id':'B','assignee_id':'actor','kind':'inspection','status':'assigned'}
    assert not assigned_task(user,task)
    task['kind']='mitigation'
    assert assigned_task(user,task)
    assert task_actions(user,task,{'status':'assigned'})==[]
    assert task_actions(user,task,{'status':'mitigation_pending'})==['actions']
    case={'site_id':'A','status':'closure_review','proof_actor_id':'actor'}
    assert case_actions(user,case)==[]
    case['proof_actor_id']='other'
    assert case_actions(user,case)==['closure-decision']
    case['site_id']='B'
    assert case_actions(user,case)==[]


@pytest.fixture
def restore_memberships():
    # Never leave authority changes behind for another test or manual demo.
    with admin() as c:
        targets=[USER['reporter2']['id'],USER['inspector']['id']]
        before=c.execute('SELECT * FROM memberships WHERE user_id=ANY(%s::uuid[])',(targets,)).fetchall()
        changes=[r['id'] for r in c.execute('SELECT id FROM membership_changes WHERE user_id=ANY(%s::uuid[])',(targets,)).fetchall()]
    yield
    with admin() as c:
        c.execute('DELETE FROM membership_changes WHERE user_id=ANY(%s::uuid[]) AND NOT (id=ANY(%s::uuid[]))',(targets,changes))
        c.execute('DELETE FROM memberships WHERE user_id=ANY(%s::uuid[])',(targets,))
        for row in before:
            c.execute('INSERT INTO memberships(tenant_id,user_id,site_id,role,active,version) VALUES(%s,%s,%s,%s,%s,%s)', tuple(row[k] for k in ('tenant_id','user_id','site_id','role','active','version')))


def test_session_capabilities_admin_directory_scope_and_device_default_deny():
    client=login('admin')
    data=client.get('/api/v1/session').json()['data']
    assert data['default_route']=='/console/access'
    assert data['memberships'][0]['capabilities']==['access.manage','settings.read','settings.write']
    response=client.get('/api/v1/access',params={'site_id':str(SITE)})
    assert response.status_code==200,response.text
    directory=response.json()['data']
    assert directory['roles'] and directory['users']
    assert not any(u['identifier']=='outsider@shield.demo' for u in directory['users'])
    assert not any('password_hash' in u or 'auth_user_id' in u for u in directory['users'])
    for name in ['reporter','reviewer','inspector','contractor','unconfigured']:
        assert login(name).get('/api/v1/access',params={'site_id':str(SITE)}).status_code==403
    other_site=str(uuid.uuid5(uuid.NAMESPACE_URL,'shield-demo/Demo corridor B'))
    assert client.get('/api/v1/access',params={'site_id':other_site}).status_code==403
    assert client.post('/api/v1/devices').status_code==403
    assert login('unconfigured').post('/api/v1/devices').status_code==403


def test_versioned_audited_membership_replay_revocation_and_self_promotion(restore_memberships):
    manager=login('admin');reporter=login('reporter2')
    body={'site_id':str(SITE),'user_id':USER['reporter2']['id'],'role':'reporter','active':False,'expected_version':1,'reason':'Synthetic revocation regression'}
    key=str(uuid.uuid4())
    result=post(manager,'/access/memberships',body,key)
    assert result['version']==2 and not result['active']
    assert post(manager,'/access/memberships',body,key)==result
    assert reporter.get('/api/v1/session').json()['data']['memberships']==[]
    assert reporter.get('/api/v1/reports').json()['data']==[]
    assert reporter.post('/api/v1/reports',json={'site_id':str(SITE),'client_report_id':str(uuid.uuid4()),'observed_at':'2026-12-05T00:00:00Z','landmark_text':'Synthetic revoked report'},headers={'Idempotency-Key':str(uuid.uuid4())}).status_code==403
    assert manager.post('/api/v1/access/memberships',json={**body,'active':True},headers={'Idempotency-Key':str(uuid.uuid4())}).status_code==409
    with admin() as c:
        assert c.execute('SELECT count(*) AS n FROM membership_changes WHERE id=%s',(result['change_id'],)).fetchone()['n']==1
        assert c.execute("SELECT count(*) AS n FROM audit_events WHERE resource_id=%s AND action='membership_revoked'",(result['change_id'],)).fetchone()['n']==1
    for role in ['reviewer','reporter','tenant_admin']:
        assert manager.post('/api/v1/access/memberships',json={**body,'user_id':USER['admin']['id'],'role':role,'active':True,'expected_version':0},headers={'Idempotency-Key':str(uuid.uuid4())}).status_code==403
    assert manager.post('/api/v1/access/memberships',json={**body,'user_id':USER['outsider']['id']},headers={'Idempotency-Key':str(uuid.uuid4())}).status_code==404
    assert manager.post('/api/v1/access/memberships',json={**body,'role':'superadmin'},headers={'Idempotency-Key':str(uuid.uuid4())}).status_code==422
    assert manager.post('/api/v1/access/memberships',json={**body,'reason':'   '},headers={'Idempotency-Key':str(uuid.uuid4())}).status_code==422
    granted=post(manager,'/access/memberships',{**body,'role':'reviewer','active':True,'expected_version':0})
    assert granted['version']==1
    assert reporter.get('/api/v1/cases',params={'site_id':str(SITE)}).status_code==200
    post(manager,'/access/memberships',{**body,'role':'reviewer','expected_version':1})
    assert reporter.get('/api/v1/cases',params={'site_id':str(SITE)}).status_code==403


def test_changed_staff_role_cannot_read_task_source_or_finalize_reserved_proof(restore_memberships):
    rep,reviewer,receipt,task=reviewed_assigned();inspector=login('inspector')
    detail=inspector.get('/api/v1/tasks/'+task['task_id']).json()['data']
    assert detail['allowed_actions']==['inspections']
    payload={'client_media_id':str(uuid.uuid4()),'mime':'image/png','size_bytes':len(png()),'purpose':'inspection_evidence','task_id':task['task_id']}
    asset=post(inspector,'/reports/'+receipt['report_id']+'/media',payload,status=201)
    manager=login('admin')
    post(manager,'/access/memberships',{'site_id':str(SITE),'user_id':USER['inspector']['id'],'role':'inspector','active':False,'expected_version':1,'reason':'Synthetic task-kind regression'})
    post(manager,'/access/memberships',{'site_id':str(SITE),'user_id':USER['inspector']['id'],'role':'contractor','active':True,'expected_version':0,'reason':'Synthetic contractor reassignment'})
    assert inspector.get('/api/v1/tasks/'+task['task_id']).status_code==404
    assert inspector.get('/api/v1/reports/'+receipt['report_id']).status_code==404
    assert task['task_id'] not in {t['id'] for t in inspector.get('/api/v1/tasks').json()['data']}
    assert inspector.put(asset['upload_url'],content=png()).status_code==403
    assert inspector.post('/api/v1/media/'+asset['media_id']+'/complete',json={},headers={'Idempotency-Key':str(uuid.uuid4())}).status_code==403
    assert inspector.post('/api/v1/reports/'+receipt['report_id']+'/media',json={**payload,'client_media_id':str(uuid.uuid4())},headers={'Idempotency-Key':str(uuid.uuid4())}).status_code==403
    actions=reviewer.get('/api/v1/cases/'+receipt['case_id']).json()['data']['allowed_actions']
    assert actions==[]


def test_membership_writes_rollback_with_audit_and_reject_cross_tenant_rls(restore_memberships,monkeypatch):
    import psycopg
    from backend.app.db import transaction, one
    manager=login('admin')
    body={'site_id':str(SITE),'user_id':USER['reporter2']['id'],'role':'inspector','active':True,'expected_version':0,'reason':'Synthetic transactional audit rollback'}
    execute=psycopg.Connection.execute
    def injected(connection,query,*args,**kwargs):
        result=execute(connection,query,*args,**kwargs)
        if isinstance(query,str) and query.startswith('INSERT INTO audit_events'):
            raise RuntimeError('Synthetic audit interruption')
        return result
    with monkeypatch.context() as patch:
        patch.setattr(psycopg.Connection,'execute',injected)
        assert manager.post('/api/v1/access/memberships',json=body,headers={'Idempotency-Key':str(uuid.uuid4())}).status_code==500
    with admin() as c:
        assert not c.execute("SELECT 1 FROM memberships WHERE user_id=%s AND role='inspector'",(body['user_id'],)).fetchone()
        assert not c.execute('SELECT 1 FROM membership_changes WHERE reason=%s',(body['reason'],)).fetchone()
    with transaction(TENANT) as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with c.transaction():
                c.execute("INSERT INTO memberships(tenant_id,user_id,site_id,role) VALUES(%s,%s,%s,'reporter')",(uuid.uuid5(uuid.NAMESPACE_URL,'shield-demo/other'),USER['outsider']['id'],uuid.uuid5(uuid.NAMESPACE_URL,'shield-demo/Other organization')))
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with c.transaction():c.execute('DELETE FROM membership_changes')
