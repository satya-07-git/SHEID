import copy,uuid
from datetime import datetime,timezone,timedelta
import pytest
from backend.app.extensions import priority_score,cell
from backend.app.configuration import DEFAULT
from test_m0 import login,post,admin,USER,SITE,TENANT
from test_admin_p1 import sandbox,owner

def test_priority_worked_example_and_unknowns():
    r=priority_score(1,True,.8,3,12,0,'now');assert r['score']==71
    r=priority_score(None,False,None,None,12,None,'now');assert r['score'] is None and r['band']=='needs_review' and r['upper']>r['lower']
    assert cell('  =HYPERLINK("bad")').startswith("'") and cell('\t1').startswith("'")

def test_export_explicit_grant_private_snapshot_and_revocation(sandbox):
    manager=login('admin');reviewer=login('reviewer');reporter=login('reporter');other=login('reviewer2')
    day=datetime.now(timezone.utc).date().isoformat();body={'site_id':str(SITE),'received_from':day,'received_to':day}
    assert reviewer.post('/api/v1/exports',json=body).status_code==403
    grant={'site_id':str(SITE),'user_id':str(USER['reviewer']['id']),'active':True,'expected_version':0,'reason':'Synthetic explicit export approval'}
    post(manager,'/access/export-grants',grant)
    key=str(uuid.uuid4());created=post(reviewer,'/exports',body,key,status=201);route='/api/v1/exports/'+created['id'];download=reviewer.get(route);assert download.status_code==200
    assert 'reporter_id' not in download.text and 'password' not in download.text and 'identifier' not in download.text
    assert other.get(route).status_code==404 and reporter.get(route).status_code==404
    assert created==post(reviewer,'/exports',body,key,status=201)
    post(manager,'/access/export-grants',{**grant,'active':False,'expected_version':1})
    assert reviewer.get(route).status_code==403
    post(manager,'/access/export-grants',{**grant,'expected_version':2})
    with admin() as c:c.execute("UPDATE private_exports SET expires_at=now()-interval '1 second' WHERE id=%s",(created['id'],))
    assert reviewer.get(route).status_code==410
    post(manager,'/access/export-grants',{**grant,'active':False,'expected_version':3})

def test_optional_scope_and_preserved_direct_links(owner):
    manager=owner;reviewer=login('reviewer');reporter=login('reporter')
    ids=[]
    for i in range(3):
        p=post(reporter,'/reports',{'client_report_id':str(uuid.uuid4()),'site_id':str(SITE),'observed_at':datetime.now(timezone.utc).isoformat(),'category':'dust_event','location':{'longitude':85+i*.0015,'latitude':21,'accuracy_m':10},'landmark_text':'SYNTHETIC extension point'},status=201)
        ids.append(p['case_id'])
    assert reviewer.get('/api/v1/cases/'+ids[0]+'/related').status_code==404
    route='/sites/'+str(SITE)+'/configuration';current=manager.get('/api/v1'+route).json()['data'];config=copy.deepcopy(DEFAULT);config['features']={k:True for k in ['priority_rules','related_observations','observation_map','visual_cue_ai']}
    proposed=post(manager,route+'/proposals',{'expected_version':current['version'],'configuration':config,'reason':'Synthetic optional review tools'});post(manager,route+'/'+str(proposed['version'])+'/publish',{'expected_version':current['version'],'reason':'Synthetic owner approval'})
    first='/cases/'+ids[0];detail=reviewer.get('/api/v1'+first).json()['data'];related=reviewer.get('/api/v1'+first+'/related').json()['data'];assert ids[1] in [x['id'] for x in related['candidates']] and ids[2] not in [x['id'] for x in related['candidates']]
    post(reviewer,first+'/related',{'expected_version':detail['version'],'related_case_id':ids[1],'reason':'Direct reviewed candidate only'})
    related=reviewer.get('/api/v1'+first+'/related').json()['data'];assert len(related['links'])==1
    assert reporter.get('/api/v1'+first+'/related').status_code==403
    priority=reviewer.get('/api/v1'+first+'/priority').json()['data'];assert priority['band']=='needs_review' and priority['components']['N'] is None
    assert reviewer.get('/api/v1'+first+'/visual-cues').json()['data']['state']=='unavailable'
    day=datetime.now(timezone.utc).date().isoformat();mapped=reviewer.get('/api/v1/sites/'+str(SITE)+'/map?received_from='+day+'&received_to='+day);assert mapped.status_code==200 and all(float(x['uncertainty_m'])>=1600 for x in mapped.json()['data']['points'])
    # Original reports and receipts survive direct linking; no transitive merge.
    with admin() as c:assert c.execute('SELECT count(*) FROM cases WHERE id=ANY(%s::uuid[])',(ids,)).fetchone()['count']==3
    p=post(manager,route+'/proposals',{'expected_version':proposed['version'],'configuration':DEFAULT,'reason':'Restore optional defaults'});post(manager,route+'/'+str(p['version'])+'/publish',{'expected_version':proposed['version'],'reason':'Restore defaults approved'})

def test_priority_queue_rejects_cursor_drift_after_as_of(owner):
    manager=owner;reviewer=login('reviewer');reviewer2=login('reviewer2');reporter=login('reporter')
    route='/sites/'+str(SITE)+'/configuration';current=manager.get('/api/v1'+route).json()['data']
    config=copy.deepcopy(DEFAULT);config['features']={k:True for k in ['priority_rules','related_observations']}
    proposed=post(manager,route+'/proposals',{'expected_version':current['version'],'configuration':config,'reason':'Enable priority queue pagination test'})
    published=post(manager,route+'/'+str(proposed['version'])+'/publish',{'expected_version':current['version'],'reason':'Approve priority queue pagination test'})
    try:
        base_time=datetime.now(timezone.utc)
        case_ids=[]
        for i in range(22):
            lon=85.0 if i<2 else 85.1+i*0.01
            p=post(reporter,'/reports',{'client_report_id':str(uuid.uuid4()),'site_id':str(SITE),'observed_at':base_time.isoformat(),'category':'dust_event','location':{'longitude':lon,'latitude':21.0,'accuracy_m':10},'landmark_text':f'SYNTHETIC queue case {i}'},status=201)
            case_ids.append(p['case_id'])

        queue_url=f'/api/v1/sites/{SITE}/priority-queue'
        page1=reviewer.get(queue_url).json()
        assert len(page1['data'])==20 and page1['next_cursor'] and page1['as_of']
        assert reviewer.get(queue_url,params={'cursor':page1['next_cursor']}).status_code==409

        # A new report received after as_of must not break frozen pagination or duplicate/omit rows.
        post(reporter,'/reports',{'client_report_id':str(uuid.uuid4()),'site_id':str(SITE),'observed_at':base_time.isoformat(),'category':'dust_event','location':{'longitude':85.0,'latitude':21.0,'accuracy_m':10},'landmark_text':'SYNTHETIC post-as_of report'},status=201)
        page2_res=reviewer.get(queue_url,params={'cursor':page1['next_cursor'],'as_of':page1['as_of']})
        assert page2_res.status_code==200,page2_res.text
        page2=page2_res.json()
        p1_ids=[x['id'] for x in page1['data']];p2_ids=[x['id'] for x in page2['data']]
        assert len(p2_ids)>=2 and set(p1_ids).isdisjoint(p2_ids) and page2['next_cursor'] is None

        # Promoting a page-2 case after as_of must return 409 instead of silently dropping it past cursor.
        promoted_id=p2_ids[0]
        detail=reviewer2.get('/api/v1/cases/'+promoted_id).json()['data']
        post(reviewer2,f'/cases/{promoted_id}/priority',{'expected_version':detail['version'],'override_band':'inspect_first','reason':'Promote page-2 case after as_of'})
        assert reviewer.get(queue_url,params={'cursor':page1['next_cursor'],'as_of':page1['as_of']}).status_code==409

        # Refreshing from page 1 succeeds and surfaces the promoted case first.
        refreshed=reviewer.get(queue_url).json()
        assert refreshed['data'][0]['id']==promoted_id

        # Linking cases after as_of invalidates subsequent cursor pages.
        link_detail=reviewer2.get('/api/v1/cases/'+case_ids[0]).json()['data']
        post(reviewer2,f'/cases/{case_ids[0]}/related',{'expected_version':link_detail['version'],'related_case_id':case_ids[1],'reason':'Direct link after as_of'})
        assert reviewer.get(queue_url,params={'cursor':refreshed['next_cursor'],'as_of':refreshed['as_of']}).status_code==409

        # Updating a case status/visual_relevance after as_of invalidates subsequent cursor pages.
        refreshed2=reviewer.get(queue_url).json()
        review_target=refreshed2['data'][-1]['id']
        review_detail=reviewer2.get('/api/v1/cases/'+review_target).json()['data']
        post(reviewer2,f'/cases/{review_target}/review',{'expected_version':review_detail['version'],'decision':'accept_for_inspection','visual_relevance':'relevant','note':'Reviewed after as_of'})
        assert reviewer.get(queue_url,params={'cursor':refreshed2['next_cursor'],'as_of':refreshed2['as_of']}).status_code==409

        # A late-committing report (transaction started before as_of, committed after page 1)
        # that sorts before cursor must return 409 rather than being silently skipped on page 2.
        refreshed3=reviewer.get(queue_url).json()
        late_rid,late_cid,late_eid=uuid.uuid4(),uuid.uuid4(),uuid.uuid4()
        late_ts=base_time-timedelta(seconds=30)
        with admin() as c:
            c.execute(
                "INSERT INTO reports(id,tenant_id,site_id,reporter_id,client_report_id,payload_hash,category,landmark_text,location_source,observed_at,received_at,schema_version,privacy_notice_version) VALUES(%s,%s,%s,%s,%s,'late','dust_event','SYNTHETIC late commit','landmark',%s,%s,1,'demo-1')",
                (late_rid,TENANT,SITE,USER['reporter']['id'],uuid.uuid4(),late_ts,late_ts),
            )
            c.execute('INSERT INTO cases(id,tenant_id,site_id,primary_report_id) VALUES(%s,%s,%s,%s)',(late_cid,TENANT,SITE,late_rid))
            c.execute("INSERT INTO case_events(id,tenant_id,case_id,actor_id,event_type,payload,version,occurred_at) VALUES(%s,%s,%s,%s,'report_received','{}'::jsonb,1,%s)",(late_eid,TENANT,late_cid,USER['reporter']['id'],late_ts))
        assert reviewer.get(queue_url,params={'cursor':refreshed3['next_cursor'],'as_of':refreshed3['as_of']}).status_code==409
    finally:
        restore=post(manager,route+'/proposals',{'expected_version':published['version'],'configuration':DEFAULT,'reason':'Restore defaults after priority queue test'})
        post(manager,route+'/'+str(restore['version'])+'/publish',{'expected_version':published['version'],'reason':'Restore defaults approved'})
