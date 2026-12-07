import hashlib,os,secrets,uuid,time,json
from datetime import datetime,timezone,timedelta,date
from pathlib import Path
from typing import Literal
from fastapi import FastAPI,Request,Response,Depends,HTTPException
from fastapi.responses import JSONResponse,FileResponse
from fastapi.exceptions import RequestValidationError
from fastapi.staticfiles import StaticFiles
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError,InvalidHashError
from psycopg.types.json import Jsonb
from .db import transaction,one,rows,ROOT
from .models import Login,Report,Review,Assign,Mitigation,Inspection,Action,Closure,Decision,Reopen,CaseLink,PriorityOverride,Media
from .security import actor,fail,ident,safe,digest,roles,operational,require,resource,can_case,can_report,event,lock_case,advance,command,signed_url,verify_url,LOCAL,ORIGINS
from .triage import BOUNDARY_NOTICE,RELATED_NOTICE,AI_NOTICE,BAND_ORDER,compute_case_priority,get_related_candidates,get_case_links,build_cases_csv
app=FastAPI(title='SHIELD M0 · synthetic demonstration',version='0.1.0')
MEDIA=Path(os.environ.get('MEDIA_ROOT',ROOT/'.runtime/media'));MEDIA.mkdir(parents=True,exist_ok=True)
ph=PasswordHasher();dummy=ph.hash(secrets.token_hex(16))
def envelope(x,request=None):return {'data':safe(x),'request_id':request.state.request_id if request else ident()}
@app.middleware('http')
async def security(request,call_next):
    request.state.request_id=ident()
    response=await call_next(request)
    response.headers.update({'X-Request-ID':request.state.request_id,'X-Content-Type-Options':'nosniff','Referrer-Policy':'no-referrer','X-Frame-Options':'DENY'})
    if request.url.path.startswith('/api/'):response.headers['Cache-Control']='no-store'
    if request.url.path not in ['/docs','/redoc']:
        response.headers['Content-Security-Policy']="default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' blob: data:; connect-src 'self'; worker-src 'self'; manifest-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
    print(json.dumps({'request_id':request.state.request_id,'method':request.method,'path':request.url.path,'status':response.status_code}),flush=True)
    return response
@app.exception_handler(HTTPException)
async def problem(request,exc):
    return JSONResponse({'type':'about:blank','title':'Request could not be completed','status':exc.status_code,'code':str(exc.status_code),'detail':exc.detail,'request_id':request.state.request_id},status_code=exc.status_code,media_type='application/problem+json')
@app.exception_handler(RequestValidationError)
async def invalid(request,exc):
    return JSONResponse({'type':'about:blank','title':'Check the entered fields','status':422,'detail':'Check required fields, permitted values and time/location.','field_errors':[{'field':'.'.join(map(str,e['loc'])),'message':e['msg']} for e in exc.errors()],'request_id':request.state.request_id},status_code=422,media_type='application/problem+json')
@app.get('/api/v1/health/live')
def live():return {'status':'alive'}
@app.get('/api/v1/health/ready')
def ready():
    with transaction() as c:one(c,'SELECT 1')
    return {'status':'ready','mode':'synthetic-demo','ai':'disabled'}
@app.post('/api/v1/session/login')
def login(body:Login,request:Request,response:Response):
    if request.headers.get('origin') not in ORIGINS:fail(403,'Request origin is not allowed.')
    key=hashlib.sha256((request.client.host+body.identifier.lower()).encode()).hexdigest()
    with transaction() as c:
        if one(c,"SELECT count(*) AS n FROM login_attempts WHERE key_hash=%s AND NOT successful AND occurred_at>now()-interval '10 minutes'",(key,))['n']>=20:fail(429,'Too many attempts. Wait ten minutes before trying again.')
        attempt=one(c,'INSERT INTO login_attempts(key_hash) VALUES(%s) RETURNING id',(key,))['id']
        u=one(c,'SELECT * FROM users WHERE identifier=%s AND active',(body.identifier.lower(),))
    try:valid=ph.verify(u['password_hash'] if u else dummy,body.password)
    except (VerifyMismatchError,InvalidHashError):valid=False
    if not valid or not u:fail(401,'Identifier or password is incorrect.')
    token=secrets.token_urlsafe(32);csrf=secrets.token_urlsafe(32)
    with transaction() as c:
        c.execute('UPDATE login_attempts SET successful=true WHERE id=%s',(attempt,))
        c.execute('INSERT INTO sessions(token_hash,user_id,csrf,expires_at) VALUES(%s,%s,%s,%s)',(hashlib.sha256(token.encode()).hexdigest(),u['id'],csrf,datetime.now(timezone.utc)+timedelta(hours=12)))
    response.set_cookie('shield_session',token,httponly=True,secure=not LOCAL,samesite='strict',max_age=43200,path='/')
    return envelope({'id':u['id'],'display_name':u['display_name'],'csrf_token':csrf},request)
@app.get('/api/v1/session')
def session(request:Request,u=Depends(actor)):
    with transaction(u['tenant_id']) as c:
        memberships=[]
        for m in u['memberships']:
            s=one(c,'SELECT name FROM sites WHERE id=%s AND active',(m['site_id'],))
            if s:memberships.append({**m,'site_name':s['name']})
    return envelope({'id':u['id'],'identifier':u['identifier'],'display_name':u['display_name'],'memberships':memberships,'csrf_token':u['csrf'],'expires_in_policy_hours':12,'demo':True},request)
@app.post('/api/v1/session/logout')
def logout(request:Request,response:Response,u=Depends(actor)):
    with transaction() as c:c.execute('UPDATE sessions SET expires_at=now() WHERE token_hash=%s',(hashlib.sha256(request.cookies['shield_session'].encode()).hexdigest(),))
    response.delete_cookie('shield_session',path='/');return envelope({'signed_out':True},request)
@app.get('/api/v1/bootstrap')
def bootstrap(site_id:uuid.UUID,request:Request,u=Depends(actor)):
    require(u,site_id,{'reporter','inspector','contractor','reviewer'})
    return envelope({'schema_version':1,'privacy_notice_version':'demo-1','site_id':site_id,'expires_at':datetime.now(timezone.utc)+timedelta(hours=24),'categories':['dust_event','road_condition','other'],'action_types':['road_cleaning_recorded','suppression_activity_recorded','monitoring_requested','referral_recorded'],'optional_flags':{'priority_rules':os.environ.get('SHIELD_FLAG_PRIORITY_RULES','1')=='1','related_observations':os.environ.get('SHIELD_FLAG_RELATED_OBSERVATIONS','1')=='1','observation_map':os.environ.get('SHIELD_FLAG_OBSERVATION_MAP','0')=='1','visual_cue_ai':os.environ.get('SHIELD_FLAG_VISUAL_CUE_AI','0')=='1','public_landing':os.environ.get('SHIELD_FLAG_PUBLIC_LANDING','0')=='1'}},request)
@app.post('/api/v1/devices',status_code=201)
def device(request:Request,u=Depends(actor)):
    with transaction(u['tenant_id']) as c:
        id=ident();c.execute('INSERT INTO devices(id,tenant_id,user_id) VALUES(%s,%s,%s)',(id,u['tenant_id'],u['id']))
    return envelope({'device_id':id,'offline_hours':24},request)

def report_view(c,u,r):
    case=one(c,'SELECT * FROM cases WHERE primary_report_id=%s',(r['id'],))
    if r['location'] is not None:
        point=one(c,'SELECT ST_X(location::geometry) AS longitude,ST_Y(location::geometry) AS latitude FROM reports WHERE id=%s',(r['id'],));r={**r,'location':point}
    media=rows(c,'SELECT id,purpose,state,rejection_reason,mime,size_bytes,created_at,(object_key IS NOT NULL) AS has_original FROM media_assets WHERE report_id=%s ORDER BY created_at',(r['id'],))
    latest=one(c,'SELECT occurred_at FROM case_events WHERE case_id=%s ORDER BY version DESC LIMIT 1',(case['id'],))
    return {**{k:v for k,v in r.items() if k not in ['payload_hash','tenant_id','reporter_id']},'case_id':case['id'],'case_status':case['status'],'disposition':case['disposition'],'closure_outcome':case['closure_outcome'],'status_updated_at':latest['occurred_at'] if latest else r['received_at'],'media':media,'ai_status':'disabled','ai_notice':AI_NOTICE}
@app.post('/api/v1/reports',status_code=201)
def create(body:Report,request:Request,u=Depends(actor)):
    require(u,body.site_id,{'reporter','inspector','reviewer'})
    payload=body.model_dump(mode='json')
    with transaction(u['tenant_id']) as c:
        def perform():
            c.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',(str(u['tenant_id'])+str(body.client_report_id),))
            old=one(c,'SELECT * FROM reports WHERE client_report_id=%s',(body.client_report_id,))
            if old:
                if old['reporter_id']!=u['id'] or old['payload_hash']!=digest(payload):fail(409,'Report ID already used for different source input.')
                v=report_view(c,u,old);return {'report_id':old['id'],'case_id':v['case_id'],'received_at':old['received_at'],'version':old['version'],'case_status':v['case_status']}
            if body.device_id:
                d=resource(c,'devices',body.device_id)
                if d['user_id']!=u['id'] or d['revoked_at']:fail(403,'Device not authorized.')
            rid,cid=ident(),ident();loc=body.location
            c.execute('INSERT INTO reports(id,tenant_id,site_id,reporter_id,client_report_id,payload_hash,category,description,landmark_text,location,location_source,accuracy_m,observed_at,schema_version,privacy_notice_version) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,CASE WHEN %s::float IS NULL THEN NULL ELSE ST_SetSRID(ST_MakePoint(%s,%s),4326)::geography END,%s,%s,%s,%s,%s)',(rid,u['tenant_id'],body.site_id,u['id'],body.client_report_id,digest(payload),body.category,body.description,body.landmark_text,loc.longitude if loc else None,loc.longitude if loc else None,loc.latitude if loc else None,loc.source if loc else 'landmark',loc.accuracy_m if loc else None,body.observed_at,body.schema_version,body.privacy_notice_version))
            c.execute('INSERT INTO cases(id,tenant_id,site_id,primary_report_id) VALUES(%s,%s,%s,%s)',(cid,u['tenant_id'],body.site_id,rid))
            case=resource(c,'cases',cid);event(c,u,case,'report_received',{'category':body.category})
            return {'report_id':rid,'case_id':cid,'received_at':resource(c,'reports',rid)['received_at'],'version':1,'case_status':'received','media_status':'none_registered'}
        result=command(c,u,request,payload,perform)
    return envelope(result,request)
@app.get('/api/v1/reports')
def own(request:Request,mine:bool=True,client_report_id:uuid.UUID|None=None,cursor:str|None=None,u=Depends(actor)):
    if not mine:fail(403,'Own-report lookup is required.')
    if set(request.query_params)-{'mine','client_report_id','cursor'}:fail(422,'Unsupported lookup filter.')
    try:offset=int(cursor or '0');assert 0<=offset<=10000
    except (ValueError,AssertionError):fail(400,'Invalid cursor.')
    with transaction(u['tenant_id']) as c:
        rs=rows(c,'SELECT * FROM reports WHERE reporter_id=%s AND (%s::uuid IS NULL OR client_report_id=%s) ORDER BY received_at DESC,id DESC LIMIT 21 OFFSET %s',(u['id'],client_report_id,client_report_id,offset))
        result=[report_view(c,u,r) for r in rs[:20] if operational(u,r['site_id'])]
    return {**envelope(result,request),'next_cursor':str(offset+20) if len(rs)>20 else None}
@app.get('/api/v1/reports/{report_id}')
def report_get(report_id:uuid.UUID,request:Request,u=Depends(actor)):
    with transaction(u['tenant_id']) as c:
        r=resource(c,'reports',report_id);can_report(c,u,r);result=report_view(c,u,r)
    return envelope(result,request)

@app.get('/api/v1/cases')
def cases(request:Request,site_id:uuid.UUID,status:str|None=None,received_from:date|None=None,received_to:date|None=None,sort:Literal['queue','priority']='queue',cursor:uuid.UUID|None=None,u=Depends(actor)):
    require(u,site_id,{'reviewer'})
    as_of=datetime.now(timezone.utc)
    with transaction(u['tenant_id']) as c:
        where="c.site_id=%s AND (%s::text IS NULL OR c.status=%s) AND (%s::date IS NULL OR r.received_at::date>=%s) AND (%s::date IS NULL OR r.received_at::date<=%s)"
        args=[site_id,status,status,received_from,received_from,received_to,received_to]
        select_cols="c.id,c.tenant_id,c.site_id,c.status,c.version,c.visual_relevance,c.priority_override_band,c.priority_override_reason,c.priority_override_actor_id,c.priority_override_at,r.id AS rep_id,r.landmark_text,r.category,r.observed_at,r.received_at,r.location,r.location_source,r.accuracy_m,r.reporter_id"
        if sort=='queue':
            anchor=None
            if cursor:
                anchor=one(c,"SELECT CASE WHEN c.status IN ('received','under_review') THEN 0 ELSE 1 END AS band,r.received_at,c.id FROM cases c JOIN reports r ON r.id=c.primary_report_id WHERE c.id=%s AND c.site_id=%s",(cursor,site_id))
                if not anchor:fail(400,'Queue cursor is outside this site. Refresh its first page.')
            if anchor:
                where+=" AND (CASE WHEN c.status IN ('received','under_review') THEN 0 ELSE 1 END,r.received_at,c.id)>(%s,%s,%s)"
                args.extend([anchor['band'],anchor['received_at'],anchor['id']])
            rs=rows(c,"SELECT "+select_cols+" FROM cases c JOIN reports r ON r.id=c.primary_report_id WHERE "+where+" ORDER BY CASE WHEN c.status IN ('received','under_review') THEN 0 ELSE 1 END,r.received_at,c.id LIMIT 21",args)
            has_more=len(rs)>20
            page=rs[:20]
        else:
            if cursor and not one(c,'SELECT 1 FROM cases WHERE id=%s AND site_id=%s',(cursor,site_id)):
                fail(400,'Queue cursor is outside this site. Refresh its first page.')
            all_rows=rows(c,"SELECT "+select_cols+" FROM cases c JOIN reports r ON r.id=c.primary_report_id WHERE "+where+" ORDER BY r.received_at,c.id LIMIT 200",args)
            enriched=[]
            for x in all_rows:
                tlist=rows(c,'SELECT t.id,t.assignee_id,t.kind,t.status,t.due_at,u.display_name AS assignee_name FROM tasks t JOIN users u ON u.id=t.assignee_id WHERE t.case_id=%s ORDER BY t.created_at',(x['id'],))
                overdue=any(t['status'] not in ('accepted',) and t['due_at']<as_of for t in tlist)
                prio=compute_case_priority(c,x,{'id':x['rep_id'],'location':x['location'],'observed_at':x['observed_at'],'received_at':x['received_at'],'reporter_id':x['reporter_id']},as_of=as_of)
                x['_tasks']=tlist;x['_overdue']=overdue;x['_prio']=prio
                enriched.append(x)
            enriched.sort(key=lambda x:(0 if x['status'] not in ('closed','unsupported') else 1,BAND_ORDER.get(x['_prio']['band'],9),0 if x['_overdue'] else 1,-x['_prio']['score_max'],x['received_at'],str(x['id'])))
            start=0
            if cursor:
                idx=next((i for i,row in enumerate(enriched) if str(row['id'])==str(cursor)),None)
                if idx is None:fail(400,'Queue cursor is outside this site. Refresh its first page.')
                start=idx+1
            page=enriched[start:start+20]
            has_more=len(enriched)>start+20
        result=[]
        for x in page:
            media_rows=rows(c,'SELECT m.id,m.state,m.purpose FROM media_assets m JOIN cases ca ON ca.primary_report_id=m.report_id WHERE ca.id=%s',(x['id'],))
            tlist=x.pop('_tasks',None)
            if tlist is None:
                tlist=rows(c,'SELECT t.id,t.assignee_id,t.kind,t.status,t.due_at,u.display_name AS assignee_name FROM tasks t JOIN users u ON u.id=t.assignee_id WHERE t.case_id=%s ORDER BY t.created_at',(x['id'],))
            overdue=x.pop('_overdue',any(t['status'] not in ('accepted',) and t['due_at']<as_of for t in tlist))
            prio=x.pop('_prio',None) or compute_case_priority(c,x,{'id':x['rep_id'],'location':x['location'],'observed_at':x['observed_at'],'received_at':x['received_at'],'reporter_id':x['reporter_id']},as_of=as_of)
            item={k:v for k,v in x.items() if k not in ('tenant_id','site_id','rep_id','location','reporter_id','priority_override_actor_id')}
            item['media']=media_rows;item['tasks']=tlist;item['priority']=prio;item['has_overdue_task']=overdue
            result.append(item)
    return {**envelope(result,request),'next_cursor':str(result[-1]['id']) if has_more and result else None,'refresh_policy':'Bounded keyset pages; refresh when states change'}
@app.get('/api/v1/cases/export')
def cases_export(request:Request,site_id:uuid.UUID,case_id:uuid.UUID|None=None,status:str|None=None,received_from:date|None=None,received_to:date|None=None,u=Depends(actor)):
    require(u,site_id,{'reviewer'})
    with transaction(u['tenant_id']) as c:
        if case_id is not None:
            cx=resource(c,'cases',case_id)
            if str(cx['site_id'])!=str(site_id):fail(404,'This record is not available in your scope.')
        s=one(c,'SELECT name FROM sites WHERE id=%s AND active',(site_id,))
        if not s:fail(404,'This record is not available in your scope.')
        csv_body=build_cases_csv(c,site_id,s['name'],case_id=case_id,status=status,received_from=received_from,received_to=received_to)
        c.execute('INSERT INTO audit_events(id,tenant_id,actor_id,action,resource_id,request_id) VALUES(%s,%s,%s,%s,%s,%s)',(ident(),u['tenant_id'],u['id'],'cases_export',case_id or site_id,request.state.request_id))
    return Response(content=csv_body,media_type='text/csv; charset=utf-8',headers={'Content-Disposition':f'attachment; filename="shield-cases-{site_id}.csv"'})
def _case_detail_payload(c,u,case_id):
    x=resource(c,'cases',case_id);require(u,x['site_id'],{'reviewer'});r=resource(c,'reports',x['primary_report_id'])
    s=one(c,'SELECT name FROM sites WHERE id=%s',(x['site_id'],))
    x['site_name']=s['name'] if s else ''
    x['report']=report_view(c,u,r);x['events']=rows(c,'SELECT event_type,payload,version,occurred_at FROM case_events WHERE case_id=%s ORDER BY version',(case_id,))
    x['tasks']=rows(c,'SELECT t.*,u.display_name AS assignee_name FROM tasks t JOIN users u ON u.id=t.assignee_id WHERE t.case_id=%s ORDER BY t.created_at',(case_id,));x['results']=rows(c,'SELECT id,kind,payload,actor_id,task_id,created_at FROM results WHERE case_id=%s ORDER BY created_at',(case_id,))
    x['assignees']=rows(c,"SELECT u.id,u.display_name,m.role FROM users u JOIN memberships m ON m.user_id=u.id WHERE m.site_id=%s AND m.active AND u.active AND m.role IN ('inspector','contractor')",(x['site_id'],))
    x['priority']=compute_case_priority(c,x,r)
    x['related_candidates']=get_related_candidates(c,x,r)
    x['links']=get_case_links(c,x)
    x['related_notice']=RELATED_NOTICE
    x['boundary_notice']=BOUNDARY_NOTICE
    x['provenance']={'mode':'synthetic-demo','reporter_identity_included':False,'ai_status':'disabled','viewed_at':datetime.now(timezone.utc)}
    return x
@app.get('/api/v1/cases/{case_id}')
def case_get(case_id:uuid.UUID,request:Request,u=Depends(actor)):
    with transaction(u['tenant_id']) as c:
        x=_case_detail_payload(c,u,case_id)
    return envelope(x,request)
@app.get('/api/v1/cases/{case_id}/related')
def case_related(case_id:uuid.UUID,request:Request,u=Depends(actor)):
    with transaction(u['tenant_id']) as c:
        x=resource(c,'cases',case_id);require(u,x['site_id'],{'reviewer'});r=resource(c,'reports',x['primary_report_id'])
        out={'case_id':x['id'],'related_candidates':get_related_candidates(c,x,r),'links':get_case_links(c,x),'related_notice':RELATED_NOTICE}
    return envelope(out,request)
@app.get('/api/v1/cases/{case_id}/summary')
def case_summary(case_id:uuid.UUID,request:Request,u=Depends(actor)):
    with transaction(u['tenant_id']) as c:
        x=_case_detail_payload(c,u,case_id)
        c.execute('INSERT INTO audit_events(id,tenant_id,actor_id,action,resource_id,request_id) VALUES(%s,%s,%s,%s,%s,%s)',(ident(),u['tenant_id'],u['id'],'case_summary_view',case_id,request.state.request_id))
    return envelope(x,request)

def case_command(id,body,request,u,run):
    with transaction(u['tenant_id']) as c:
        x=resource(c,'cases',id);require(u,x['site_id'],{'reviewer'})
        def perform():
            case=lock_case(c,id,body.expected_version)
            return run(c,case)
        result=command(c,u,request,body.model_dump(mode='json'),perform)
    return envelope(result,request)
def case_result(case):return {'case_id':case['id'],'case_version':case['version'],'status':case['status']}
@app.post('/api/v1/cases/{case_id}/review')
def review(case_id:uuid.UUID,body:Review,request:Request,u=Depends(actor)):
    def run(c,x):
        if x['status'] not in ['received','under_review','inspected']:fail(409,'Case is not awaiting review.')
        advance(c,x,'unsupported' if body.decision=='unsupported' else 'under_review',visual_relevance=body.visual_relevance,disposition=body.note if body.decision=='unsupported' else None)
        event(c,u,x,'review_recorded',body.model_dump());return case_result(x)
    return case_command(case_id,body,request,u,run)
def new_task(c,u,x,body,kind):
    who=one(c,'SELECT u.id FROM users u JOIN memberships m ON m.user_id=u.id WHERE u.id=%s AND m.site_id=%s AND u.active AND m.active AND m.role=ANY(%s)',(body.assignee_id,x['site_id'],['inspector'] if kind=='inspection' else ['inspector','contractor']))
    if not who:fail(422,'Choose an active authorized assignee for this site and task kind.')
    if not body.due_at.tzinfo:fail(422,'Due time must include its timezone.')
    tid=ident();c.execute('INSERT INTO tasks(id,tenant_id,site_id,case_id,assignee_id,kind,due_at,instructions,action_type) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)',(tid,u['tenant_id'],x['site_id'],x['id'],body.assignee_id,kind,body.due_at,body.instructions,getattr(body,'action_type',None)))
    advance(c,x,'assigned' if kind=='inspection' else 'mitigation_pending');event(c,u,x,kind+'_assigned',{'task_id':tid,'assignee_id':body.assignee_id,'due_at':body.due_at})
    return {**case_result(x),'task_id':tid,'task_version':1,'kind':kind}
@app.post('/api/v1/cases/{case_id}/assign')
def assign(case_id:uuid.UUID,body:Assign,request:Request,u=Depends(actor)):
    def run(c,x):
        if x['status'] not in ['under_review','inspected']:fail(409,'Review this case before assigning an inspection.')
        return new_task(c,u,x,body,'inspection')
    return case_command(case_id,body,request,u,run)
@app.post('/api/v1/cases/{case_id}/links',status_code=201)
def link_case(case_id:uuid.UUID,body:CaseLink,request:Request,u=Depends(actor)):
    def run(c,x):
        if str(body.target_case_id)==str(case_id):fail(422,'Cannot link a case to itself.')
        target=resource(c,'cases',body.target_case_id)
        if str(target['site_id'])!=str(x['site_id']):fail(404,'This record is not available in your scope.')
        pair_key=str(u['tenant_id'])+':'+':'.join(sorted([str(case_id),str(body.target_case_id)]))
        c.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',(pair_key,))
        existing=one(c,'SELECT id FROM case_links WHERE tenant_id=%s AND ((source_case_id=%s AND target_case_id=%s) OR (source_case_id=%s AND target_case_id=%s))',(u['tenant_id'],case_id,body.target_case_id,body.target_case_id,case_id))
        if existing:fail(409,'These cases are already linked.')
        r1=resource(c,'reports',x['primary_report_id']);r2=resource(c,'reports',target['primary_report_id'])
        dist=None
        if r1['location'] is not None and r2['location'] is not None:
            dist_row=one(c,'SELECT round(ST_Distance(%s::geography,%s::geography)::numeric,1)::float AS d',(r1['location'],r2['location']))
            dist=dist_row['d'] if dist_row else None
        byte_match=bool(one(c,"SELECT 1 FROM media_assets m1 JOIN media_assets m2 ON m1.sha256=m2.sha256 WHERE m1.report_id=%s AND m2.report_id=%s AND m1.sha256 IS NOT NULL AND m1.state<>'rejected' AND m2.state<>'rejected' LIMIT 1",(r1['id'],r2['id'])))
        lid=ident()
        c.execute('INSERT INTO case_links(id,tenant_id,site_id,source_case_id,target_case_id,link_type,reason,distance_m,byte_match,actor_id) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)',(lid,u['tenant_id'],x['site_id'],case_id,body.target_case_id,body.link_type,body.reason,dist,byte_match,u['id']))
        advance(c,x,x['status'])
        event(c,u,x,'case_linked',{'link_id':lid,'target_case_id':body.target_case_id,'link_type':body.link_type,'reason':body.reason,'distance_m':dist,'byte_match':byte_match})
        return {**case_result(x),'link_id':lid,'target_case_id':str(body.target_case_id),'link_type':body.link_type}
    return case_command(case_id,body,request,u,run)
@app.post('/api/v1/cases/{case_id}/priority-override')
def priority_override(case_id:uuid.UUID,body:PriorityOverride,request:Request,u=Depends(actor)):
    def run(c,x):
        override_at=datetime.now(timezone.utc) if body.priority_band is not None else None
        actor_id=u['id'] if body.priority_band is not None else None
        advance(c,x,x['status'],priority_override_band=body.priority_band,priority_override_reason=body.reason,priority_override_actor_id=actor_id,priority_override_at=override_at)
        event(c,u,x,'priority_overridden',body.model_dump())
        return {**case_result(x),'priority_override_band':body.priority_band}
    return case_command(case_id,body,request,u,run)
@app.post('/api/v1/cases/{case_id}/mitigation-tasks')
def mitigation(case_id:uuid.UUID,body:Mitigation,request:Request,u=Depends(actor)):
    def run(c,x):
        if x['status']!='inspected':fail(409,'An inspected case is required for mitigation assignment.')
        return new_task(c,u,x,body,'mitigation')
    return case_command(case_id,body,request,u,run)
@app.get('/api/v1/tasks')
def tasks(request:Request,mine:bool=True,u=Depends(actor)):
    if not mine:fail(403,'Only your assigned tasks are available here.')
    with transaction(u['tenant_id']) as c:
        rs=rows(c,"SELECT t.*,r.landmark_text,r.category,c.version AS case_version,c.primary_report_id FROM tasks t JOIN cases c ON c.id=t.case_id JOIN reports r ON r.id=c.primary_report_id WHERE t.assignee_id=%s ORDER BY CASE WHEN t.status IN ('submitted','accepted') THEN 1 ELSE 0 END,t.due_at,t.id LIMIT 100",(u['id'],))
        rs=[x for x in rs if roles(u,x['site_id']).intersection({'inspector','contractor'})]
    return envelope(rs,request)
@app.get('/api/v1/tasks/{task_id}')
def task_get(task_id:uuid.UUID,request:Request,u=Depends(actor)):
    with transaction(u['tenant_id']) as c:
        t=resource(c,'tasks',task_id)
        if t['assignee_id']!=u['id'] and 'reviewer' not in roles(u,t['site_id']):fail(404,'Task not available.')
        require(u,t['site_id'],{'inspector','contractor','reviewer'})
        ca=resource(c,'cases',t['case_id']);r=resource(c,'reports',ca['primary_report_id'])
        t.update(case_version=ca['version'],case_status=ca['status'],primary_report_id=r['id'],landmark_text=r['landmark_text'])
        t['media']=rows(c,'SELECT id,state,purpose,rejection_reason FROM media_assets WHERE task_id=%s',(task_id,))
    return envelope(t,request)
def validate_evidence(c,u,case,task,ids):
    for id in ids:
        m=resource(c,'media_assets',id)
        if m['report_id']!=case['primary_report_id'] or m['task_id']!=task['id'] or m['state']!='ready':fail(422,'Evidence must be ready and belong to this task and case.')

def result_command(task_id,body,request,u,kind):
    with transaction(u['tenant_id']) as c:
        t=resource(c,'tasks',task_id)
        require(u,t['site_id'],{'inspector'} if kind=='inspection' else {'inspector','contractor'})
        if t['assignee_id']!=u['id']:fail(403,'Only the assigned actor may record this result.')
        def perform():
            ca=one(c,'SELECT * FROM cases WHERE id=%s FOR UPDATE',(t['case_id'],))
            task=one(c,'SELECT * FROM tasks WHERE id=%s FOR UPDATE',(task_id,))
            if task['kind']!=('inspection' if kind=='inspection' else 'mitigation') or task['version']!=body.expected_version or task['status'] not in ['assigned','rework','in_progress']:fail(409,'Task changed or already submitted. Preserve intent and refresh.')
            if ca['status']!=('assigned' if kind=='inspection' else 'mitigation_pending'):fail(409,'Case no longer permits this result.')
            validate_evidence(c,u,ca,task,body.evidence_media_ids)
            when=body.visited_at if kind=='inspection' else body.occurred_at
            if not when.tzinfo or when>datetime.now(timezone.utc)+timedelta(minutes=10):fail(422,'Check the result time and timezone.')
            if kind=='action' and body.action_type!=task['action_type']:fail(422,'Use the action type approved for this task.')
            rid=ident();data=body.model_dump(mode='json');c.execute('INSERT INTO results(id,tenant_id,case_id,task_id,actor_id,kind,payload) VALUES(%s,%s,%s,%s,%s,%s,%s)',(rid,u['tenant_id'],ca['id'],task_id,u['id'],kind,Jsonb(data)))
            for mid in body.evidence_media_ids:c.execute('INSERT INTO evidence_links(tenant_id,result_id,media_id) VALUES(%s,%s,%s)',(u['tenant_id'],rid,mid))
            c.execute("UPDATE tasks SET status='submitted',version=version+1 WHERE id=%s",(task_id,))
            advance(c,ca,'inspected' if kind=='inspection' else 'mitigation_pending',proof_actor_id=u['id'])
            event(c,u,ca,kind+'_recorded',{'record_id':rid,**data});return {**case_result(ca),'record_id':rid,'task_version':task['version']+1}
        out=command(c,u,request,body.model_dump(mode='json'),perform)
    return envelope(out,request)
@app.post('/api/v1/tasks/{task_id}/inspections',status_code=201)
def inspection(task_id:uuid.UUID,body:Inspection,request:Request,u=Depends(actor)):return result_command(task_id,body,request,u,'inspection')
@app.post('/api/v1/tasks/{task_id}/actions',status_code=201)
def action(task_id:uuid.UUID,body:Action,request:Request,u=Depends(actor)):return result_command(task_id,body,request,u,'action')
@app.post('/api/v1/cases/{case_id}/closure-requests')
def closure_request(case_id:uuid.UUID,body:Closure,request:Request,u=Depends(actor)):
    with transaction(u['tenant_id']) as c:
        ca=resource(c,'cases',case_id);require(u,ca['site_id'],{'inspector','contractor','reviewer'})
        def perform():
            x=lock_case(c,case_id,body.expected_version)
            result=one(c,'SELECT * FROM results WHERE case_id=%s ORDER BY created_at DESC,id DESC LIMIT 1',(case_id,))
            if not result or result['actor_id']!=u['id'] or x['status'] not in ['inspected','mitigation_pending']:fail(409,'Only the actor of an accepted result can request its review.')
            isaction=result['kind']=='action'
            if isaction!=(body.outcome=='action_recorded'):fail(422,'Outcome must match the recorded work.')
            if not isaction and (result['payload']['finding'] not in ['not_observed_during_visit','referred','wrong_location'] or body.outcome!=result['payload']['finding']):fail(422,'This finding requires further inspection/mitigation, not this closure.')
            t=resource(c,'tasks',result['task_id']);validate_evidence(c,u,x,t,body.evidence_media_ids)
            if isaction and not body.evidence_media_ids and not (body.exception_reason or '').strip():fail(422,'Ready action proof or a reason for independent exception review is required.')
            # Do not allow a pending proof claim to bypass readiness with an unrelated image.
            if isaction and body.evidence_media_ids and not set(map(str,body.evidence_media_ids)).issubset(set(result['payload']['evidence_media_ids'])):fail(422,'Proof must be linked to the accepted action result.')
            advance(c,x,'closure_review',closure_outcome=body.outcome,disposition=body.note,proof_actor_id=u['id']);event(c,u,x,'closure_requested',body.model_dump());return case_result(x)
        out=command(c,u,request,body.model_dump(mode='json'),perform)
    return envelope(out,request)
@app.post('/api/v1/cases/{case_id}/closure-decision')
def close(case_id:uuid.UUID,body:Decision,request:Request,u=Depends(actor)):
    def run(c,x):
        if x['status']!='closure_review':fail(409,'Case is not awaiting independent closure review.')
        if x['proof_actor_id']==u['id']:fail(403,'You cannot approve or review your own proof, even with several roles.')
        status='closed' if body.decision=='approve' else ('mitigation_pending' if x['closure_outcome']=='action_recorded' else 'assigned')
        if body.decision=='request_rework':c.execute("UPDATE tasks SET status='rework',version=version+1 WHERE id=(SELECT task_id FROM results WHERE case_id=%s ORDER BY created_at DESC LIMIT 1)",(case_id,))
        else:c.execute("UPDATE tasks SET status='accepted',version=version+1 WHERE case_id=%s AND status='submitted'",(case_id,))
        advance(c,x,status,disposition=body.reason);event(c,u,x,'closure_'+body.decision,body.model_dump());return case_result(x)
    return case_command(case_id,body,request,u,run)
@app.post('/api/v1/cases/{case_id}/reopen')
def reopen(case_id:uuid.UUID,body:Reopen,request:Request,u=Depends(actor)):
    def run(c,x):
        if x['status'] not in ['closed','unsupported']:fail(409,'Only a disposed case can be reopened.')
        advance(c,x,'under_review',disposition=body.reason,proof_actor_id=None);event(c,u,x,'case_reopened',body.model_dump());return case_result(x)
    return case_command(case_id,body,request,u,run)

@app.post('/api/v1/reports/{report_id}/media',status_code=201)
def reserve(report_id:uuid.UUID,body:Media,request:Request,u=Depends(actor)):
    with transaction(u['tenant_id']) as c:
        r=resource(c,'reports',report_id)
        if body.purpose=='source':
            if r['reporter_id']!=u['id'] and 'reviewer' not in roles(u,r['site_id']):fail(403,'Source upload is not permitted.')
            require(u,r['site_id'],{'reporter','inspector','reviewer'})
        else:
            t=resource(c,'tasks',body.task_id);ca=resource(c,'cases',t['case_id'])
            if ca['primary_report_id']!=report_id or t['kind']!=('inspection' if body.purpose=='inspection_evidence' else 'mitigation') or t['assignee_id']!=u['id']:fail(403,'Proof must match your assigned task and case.')
            require(u,t['site_id'],{'inspector','contractor'})
        def perform():
            c.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',(str(report_id)+'media',))
            old=one(c,'SELECT * FROM media_assets WHERE client_media_id=%s',(body.client_media_id,))
            if old:
                if str(old['report_id'])!=str(report_id) or old['uploader_id']!=u['id'] or old['purpose']!=body.purpose or old['task_id']!=body.task_id or old['size_bytes']!=body.size_bytes or old['mime']!=body.mime or old['claimed_sha256']!=body.sha256:fail(409,'Media ID already used for different input.')
                return {'media_id':old['id']}
            n=one(c,"SELECT count(*) AS n FROM media_assets WHERE report_id=%s AND purpose=%s AND state NOT IN ('rejected','expired') AND (%s::uuid IS NULL OR task_id=%s)",(report_id,body.purpose,body.task_id,body.task_id))['n']
            if n>=3:fail(422,'Maximum three active images per report or task.')
            mid=ident();c.execute('INSERT INTO media_assets(id,tenant_id,report_id,client_media_id,uploader_id,purpose,task_id,mime,size_bytes,claimed_sha256) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)',(mid,u['tenant_id'],report_id,body.client_media_id,u['id'],body.purpose,body.task_id,body.mime,body.size_bytes,body.sha256));return {'media_id':mid}
        out=command(c,u,request,body.model_dump(mode='json'),perform);m=resource(c,'media_assets',out['media_id'])
        out={**out,'upload_url':signed_url(m,u,'upload'),'expires_in':300,'state':m['state']}
    return envelope(out,request)
@app.put('/api/v1/media/{media_id}/bytes')
async def upload(media_id:uuid.UUID,request:Request,u=Depends(actor)):
    with transaction(u['tenant_id']) as c:
        m=resource(c,'media_assets',media_id);verify_url(request,m,u,'upload')
        if m['uploader_id']!=u['id']:fail(403,'Only this asset’s uploader can transfer it.')
        r=resource(c,'reports',m['report_id']);require(u,r['site_id'],{'reporter','inspector','contractor','reviewer'})
        if m['task_id']:
            task=resource(c,'tasks',m['task_id'])
            if task['assignee_id']!=u['id']:fail(403,'This proof task is no longer assigned to you.')
        if m['state'] not in ['reserved','uploading']:fail(409,'This upload was already finalized.')
    temp=MEDIA/(ident()+'.upload');size=0
    try:
        with temp.open('wb') as f:
            async for chunk in request.stream():
                size+=len(chunk)
                if size>5242880:fail(413,'Image exceeds 5 MB. Replace it; your report is retained.')
                f.write(chunk)
        if size!=m['size_bytes']:fail(422,'Uploaded size does not match the reservation.')
        with transaction(u['tenant_id']) as c:
            current=one(c,'SELECT * FROM media_assets WHERE id=%s FOR UPDATE',(media_id,))
            if current['state'] not in ['reserved','uploading']:fail(409,'Upload already finalized.')
            key=str(temp.name);c.execute("UPDATE media_assets SET state='uploading',object_key=%s WHERE id=%s",(key,media_id));temp=None
    finally:
        if temp and temp.exists():temp.unlink()
    return envelope({'uploaded':True,'media_id':media_id},request)
@app.post('/api/v1/media/{media_id}/complete',status_code=202)
def complete(media_id:uuid.UUID,request:Request,u=Depends(actor)):
    with transaction(u['tenant_id']) as c:
        m=resource(c,'media_assets',media_id)
        if m['uploader_id']!=u['id']:fail(403,'Only this uploader can finalize the asset.')
        r=resource(c,'reports',m['report_id']);require(u,r['site_id'],{'reporter','inspector','contractor','reviewer'})
        if m['task_id']:
            task=resource(c,'tasks',m['task_id'])
            if task['assignee_id']!=u['id']:fail(403,'This proof task is no longer assigned to you.')
        def perform():
            x=one(c,'SELECT * FROM media_assets WHERE id=%s FOR UPDATE',(media_id,))
            if x['state']=='uploading' and x['object_key'] and (MEDIA/x['object_key']).is_file():
                c.execute("UPDATE media_assets SET state='quarantined' WHERE id=%s",(media_id,))
                c.execute('INSERT INTO jobs(id,tenant_id,media_id,kind,dedupe_key) VALUES(%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING',(ident(),u['tenant_id'],media_id,'media.validate','media:'+str(media_id)))
            elif x['state'] not in ['quarantined','ready','rejected']:fail(409,'Upload bytes before requesting validation.')
            return {'media_id':media_id,'state':'quarantined'}
        out=command(c,u,request,{},perform)
    return envelope(out,request)
@app.get('/api/v1/media/{media_id}/download')
def download(media_id:uuid.UUID,request:Request,variant:Literal['derivative','original']='derivative',u=Depends(actor)):
    with transaction(u['tenant_id']) as c:
        m=resource(c,'media_assets',media_id);r=resource(c,'reports',m['report_id']);can_report(c,u,r)
        if m['purpose']!='source' and r['reporter_id']==u['id'] and 'reviewer' not in roles(u,r['site_id']):fail(403,'Task proof is restricted to authorized staff.')
        if m['state']!='ready':fail(409,'This photo is not ready. The report remains available.')
        kind='download'
        if variant=='original':
            if 'reviewer' not in roles(u,r['site_id']):fail(403,'Original upload access is restricted to authorized reviewers.')
            if not m['object_key']:fail(409,'Original photo bytes are unavailable.')
            kind='download_original'
        c.execute('INSERT INTO audit_events(id,tenant_id,actor_id,action,resource_id,request_id) VALUES(%s,%s,%s,%s,%s,%s)',(ident(),u['tenant_id'],u['id'],'media_view',media_id,request.state.request_id))
        out={'url':signed_url(m,u,kind),'expires_in':300,'variant':variant}
    return envelope(out,request)
@app.get('/api/v1/media/{media_id}/bytes')
def media_bytes(media_id:uuid.UUID,request:Request,u=Depends(actor)):
    kind=request.query_params.get('kind','download')
    if kind not in ('download','download_original'):fail(403,'The private file link has expired or is invalid.')
    with transaction(u['tenant_id']) as c:
        m=resource(c,'media_assets',media_id);r=resource(c,'reports',m['report_id']);can_report(c,u,r);verify_url(request,m,u,kind)
        if m['purpose']!='source' and r['reporter_id']==u['id'] and 'reviewer' not in roles(u,r['site_id']):fail(403,'Proof restricted to authorized staff.')
        if m['state']!='ready':fail(409,'Photo not ready.')
        if kind=='download_original':
            if 'reviewer' not in roles(u,r['site_id']):fail(403,'Original upload access is restricted to authorized reviewers.')
            if not m['object_key']:fail(404,'Original photo bytes are unavailable.')
            file=MEDIA/m['object_key'];mime=m['mime']
        else:
            file=MEDIA/m['derivative_key'];mime='image/jpeg'
    return FileResponse(file,media_type=mime,headers={'Cache-Control':'private, no-store'})

# The SPA shell is public, but operational data is always obtained through the scoped API.
DIST=ROOT/'frontend/dist'
if DIST.exists():
    app.mount('/assets',StaticFiles(directory=DIST/'assets'),name='assets')
    @app.get('/{path:path}',include_in_schema=False)
    def frontend(path:str):
        if path.startswith('api/'):fail(404,'Endpoint not available.')
        if path in ['sw.js','manifest.webmanifest','icon.svg']:return FileResponse(DIST/path,headers={'Cache-Control':'no-cache'})
        return FileResponse(DIST/'index.html',headers={'Cache-Control':'no-cache'})
