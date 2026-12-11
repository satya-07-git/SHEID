"""Scoped P1 exports and opt-in M1 review context; no external feeds or automatic decisions."""
import csv,io,json,math,os,uuid
from datetime import date,datetime,timezone,timedelta
from zoneinfo import ZoneInfo,ZoneInfoNotFoundError
from fastapi import APIRouter,Depends,Request
from pydantic import Field,model_validator
from psycopg.types.json import Jsonb
from .db import transaction,one,rows
from .security import actor,require_capability,fail,ident,safe,command,resource,lock_case,event
from .models import Explain,Strict
from .configuration import configuration
router=APIRouter(prefix='/api/v1')
FLAGS=('priority_rules','related_observations','observation_map','visual_cue_ai')
LIMITATION='Synthetic demonstration; reported observations are not AQI measurements, proof of a violation or a safe-air declaration.'
STATES={'received','under_review','assigned','inspected','mitigation_pending','closure_review','closed','unsupported'}
def resolve_tz(tz_name:str|None=None):
    if tz_name:
        try:return ZoneInfo(tz_name)
        except (ZoneInfoNotFoundError,ValueError,OSError):fail(422,'Unknown timezone.')
    configured=os.environ.get('SHIELD_TIMEZONE')
    if configured:
        try:return ZoneInfo(configured)
        except (ZoneInfoNotFoundError,ValueError,OSError):pass
    return datetime.now().astimezone().tzinfo or timezone.utc
def date_bounds(received_from:date|None,received_to:date|None,tz_name:str|None=None):
    if received_from is None and received_to is None:return None,None
    tz=resolve_tz(tz_name)
    start=datetime.combine(received_from,datetime.min.time(),tzinfo=tz) if received_from else None
    end=datetime.combine(received_to+timedelta(days=1),datetime.min.time(),tzinfo=tz) if received_to else None
    return start,end
def feature_flags(c,site):return {name:bool(configuration(c,site)['configuration'].get('features',{}).get(name,False)) for name in FLAGS}
def enabled(c,u,site,flag):
    require_capability(u,site,'case.review')
    if not feature_flags(c,site)[flag]:fail(404,'This optional feature is disabled for this site.')
def audit(c,u,action,id):c.execute('INSERT INTO audit_events(id,tenant_id,actor_id,action,resource_id,request_id) VALUES(%s,%s,%s,%s,%s,%s)',(ident(),u['tenant_id'],u['id'],action,id,u['request'].state.request_id))
class ExportGrant(Explain):
    site_id:uuid.UUID
    user_id:uuid.UUID
    active:bool
    expected_version:int=Field(ge=0)
@router.post('/access/export-grants')
def export_grant(body:ExportGrant,request:Request,u=Depends(actor)):
    require_capability(u,body.site_id,'access.manage')
    if str(body.user_id)==str(u['id']):fail(403,'Another site administrator must change your export privilege.')
    with transaction(u['tenant_id']) as c:
        c.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',('access:'+str(body.site_id),))
        if not one(c,"SELECT 1 FROM memberships WHERE site_id=%s AND user_id=%s AND role='tenant_admin' AND active",(body.site_id,u['id'])):fail(403,'Administration access was revoked.')
        def perform():
            if body.active and not one(c,"SELECT 1 FROM memberships m JOIN users u ON u.id=m.user_id WHERE m.site_id=%s AND m.user_id=%s AND m.role='reviewer' AND m.active AND u.active",(body.site_id,body.user_id)):fail(409,'Export access requires a currently active reviewer at this site.')
            old=one(c,'SELECT version FROM site_export_grants WHERE site_id=%s AND user_id=%s ORDER BY version DESC LIMIT 1',(body.site_id,body.user_id))
            version=old['version'] if old else 0
            if version!=body.expected_version:fail(409,'Export grant changed. Refresh before retrying.')
            c.execute('INSERT INTO site_export_grants(tenant_id,site_id,user_id,version,active,actor_id,reason) VALUES(%s,%s,%s,%s,%s,%s,%s)',(u['tenant_id'],body.site_id,body.user_id,version+1,body.active,u['id'],body.reason));audit(c,u,'export_privilege_changed',body.user_id)
            return {'version':version+1,'active':body.active}
        result=command(c,u,request,body.model_dump(mode='json'),perform)
    return {'data':result}
class ExportRequest(Strict):
    site_id:uuid.UUID
    received_from:date
    received_to:date
    states:list[str]=Field(default_factory=list,max_length=8)
    format:str=Field(default='csv',pattern='^csv$')
    tz:str|None=Field(default=None,max_length=64)
    @model_validator(mode='after')
    def window(self):
        if self.received_to<self.received_from or (self.received_to-self.received_from).days>366:raise ValueError('Choose an ordered date range of at most 366 days.')
        if any(x not in STATES for x in self.states):raise ValueError('Unknown case state.')
        return self

def export_access(c,u,site):
    require_capability(u,site,'case.review')
    latest=one(c,'SELECT active FROM site_export_grants WHERE site_id=%s AND user_id=%s ORDER BY version DESC LIMIT 1',(site,u['id']))
    if not latest or not latest['active']:fail(403,'A separate site export grant is required.')
@router.post('/exports',status_code=201)
def create_export(body:ExportRequest,request:Request,u=Depends(actor)):
    start_at,end_at=date_bounds(body.received_from,body.received_to,body.tz)
    with transaction(u['tenant_id']) as c:
        export_access(c,u,body.site_id)
        def perform():
            data=rows(c,"SELECT c.id AS case_id,c.status,c.disposition,r.id AS report_id,r.category,r.landmark_text,r.description,r.observed_at,r.received_at FROM cases c JOIN reports r ON r.id=c.primary_report_id WHERE c.site_id=%s AND r.received_at >= %s AND r.received_at < %s AND (%s OR c.status=ANY(%s)) ORDER BY r.received_at,c.id LIMIT 501",(body.site_id,start_at,end_at,not body.states,body.states))
            if len(data)>500:fail(422,'More than 500 cases match. Narrow the date range or state filter.')
            for item in data:
                item['timeline']=rows(c,'SELECT event_type,version,occurred_at FROM case_events WHERE case_id=%s ORDER BY version',(item['case_id'],))
                item['results']=rows(c,'SELECT kind,payload,created_at FROM results WHERE case_id=%s ORDER BY created_at,id',(item['case_id'],))
                # Result provenance without staff identity, evidence URLs or arbitrary payload keys.
                item['results']=[{'kind':r['kind'],'created_at':r['created_at'],**{k:r['payload'][k] for k in ('finding','action_type','visited_at','occurred_at','note') if k in r['payload']}} for r in item['results']]
            eid=ident();c.execute("INSERT INTO private_exports(id,tenant_id,site_id,actor_id,filters,snapshot,expires_at) VALUES(%s,%s,%s,%s,%s,%s,now()+interval '15 minutes')",(eid,u['tenant_id'],body.site_id,u['id'],Jsonb(body.model_dump(mode='json')),Jsonb(safe(data))));audit(c,u,'export_created',eid)
            return {'id':eid,'state':'ready','count':len(data),'expires_in_seconds':900}
        result=command(c,u,request,body.model_dump(mode='json'),perform)
    return {'data':result}
@router.get('/exports')
def export_history(site_id:uuid.UUID,u=Depends(actor)):
    with transaction(u['tenant_id']) as c:
        export_access(c,u,site_id)
        items=rows(c,"SELECT id,filters,created_at,expires_at,CASE WHEN expires_at>now() THEN 'ready' ELSE 'expired' END AS state FROM private_exports WHERE site_id=%s AND actor_id=%s ORDER BY created_at DESC,id DESC LIMIT 30",(site_id,u['id']))
    return {'data':safe(items)}
def cell(v):
    text='' if v is None else str(v)
    if text.lstrip().startswith(('=','+','-','@')) or text.startswith(('\t','\r','\n')):text="'"+text
    return text
@router.get('/exports/{export_id}')
def download_export(export_id:uuid.UUID,u=Depends(actor)):
    with transaction(u['tenant_id']) as c:
        item=resource(c,'private_exports',export_id)
        if item['actor_id']!=u['id']:fail(404,'Export is not available to this account.')
        export_access(c,u,item['site_id'])
        if item['expires_at']<=datetime.now(timezone.utc):fail(410,'Export expired. Generate a fresh authorized snapshot.')
        audit(c,u,'export_downloaded',export_id)
        output=io.StringIO(newline='');w=csv.writer(output)
        fields=['case_id','report_id','status','category','landmark_text','description','observed_at','received_at','disposition']
        w.writerow(fields+['timeline','results','limitations'])
        for row in item['snapshot']:w.writerow([cell(row.get(k)) for k in fields]+[cell(json.dumps(row['timeline'])),cell(json.dumps(row['results'])),LIMITATION])
    return {'data':safe({'id':export_id,'format':'csv','content':output.getvalue(),'cases':item['snapshot'],'limitations':LIMITATION,'created_at':item['created_at'],'expires_at':item['expires_at']})}

@router.get('/public/config')
def public_config():return {'data':{'public_landing':os.environ.get('SHIELD_PUBLIC_LANDING')=='1'}}

@router.get('/sites/{site_id}/map')
def observation_map(site_id:uuid.UUID,received_from:date,received_to:date,tz:str|None=None,u=Depends(actor)):
    if received_to<received_from or (received_to-received_from).days>31:fail(422,'Map date window must be at most 31 days.')
    start_at,end_at=date_bounds(received_from,received_to,tz)
    with transaction(u['tenant_id']) as c:
        enabled(c,u,site_id,'observation_map')
        points=rows(c,"SELECT c.id,c.status,r.observed_at,r.landmark_text,round(ST_X(r.location::geometry)::numeric,2) longitude,round(ST_Y(r.location::geometry)::numeric,2) latitude,GREATEST(COALESCE(r.accuracy_m,0),1600) AS uncertainty_m FROM cases c JOIN reports r ON r.id=c.primary_report_id WHERE c.site_id=%s AND r.location IS NOT NULL AND r.received_at >= %s AND r.received_at < %s ORDER BY r.received_at,c.id LIMIT 501",(site_id,start_at,end_at))
        if len(points)>500:fail(422,'Narrow the map window to 500 located observations or fewer.')
    return {'data':safe({'points':points,'as_of':datetime.now(timezone.utc),'legend':'Reported observations; not a measured pollution surface','location_notice':'Coordinates rounded to 0.01 degree; uncertainty at least 1.6 km. No resident home pins or external tiles.'})}

def candidates(c,case):
    return rows(c,"SELECT x.id,x.status,r.landmark_text,r.observed_at,r.accuracy_m,round(ST_Distance(r.location,s.location)) distance_m,EXISTS(SELECT 1 FROM media_assets a JOIN media_assets b ON b.sha256=a.sha256 AND b.sha256 IS NOT NULL WHERE a.report_id=s.id AND b.report_id=r.id) AS byte_reuse FROM cases x JOIN reports r ON r.id=x.primary_report_id JOIN reports s ON s.id=%s WHERE x.site_id=%s AND x.id<>%s AND r.location IS NOT NULL AND s.location IS NOT NULL AND ST_DWithin(r.location,s.location,250) AND abs(extract(epoch FROM r.observed_at-s.observed_at))<=86400 ORDER BY distance_m,x.id LIMIT 50",(case['primary_report_id'],case['site_id'],case['id']))
class LinkRequest(Explain):
    related_case_id:uuid.UUID
    expected_version:int=Field(ge=1)
@router.get('/cases/{case_id}/related')
def related(case_id:uuid.UUID,u=Depends(actor)):
    with transaction(u['tenant_id']) as c:
        case=resource(c,'cases',case_id);enabled(c,u,case['site_id'],'related_observations')
        found=candidates(c,case);links=rows(c,'SELECT case_id,related_case_id,reason,created_at FROM case_links WHERE site_id=%s AND (case_id=%s OR related_case_id=%s) ORDER BY created_at',(case['site_id'],case_id,case_id))
    return {'data':safe({'candidates':found,'links':links,'limitations':'250m / 24h candidate window is a design hypothesis. Exact byte reuse is not proof of fraud. Links preserve each original and do not imply a common source.'})}
@router.post('/cases/{case_id}/related')
def link_related(case_id:uuid.UUID,body:LinkRequest,request:Request,u=Depends(actor)):
    with transaction(u['tenant_id']) as c:
        case=resource(c,'cases',case_id);enabled(c,u,case['site_id'],'related_observations')
        def perform():
            if case_id==body.related_case_id:fail(422,'Choose a different observation to link.')
            pair=sorted([str(case_id),str(body.related_case_id)]);c.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',('related:'+':'.join(pair),))
            locked={}
            for cid in pair:
                if cid==str(case_id):locked[cid]=lock_case(c,case_id,body.expected_version)
                else:
                    other_row=one(c,'SELECT * FROM cases WHERE id=%s FOR UPDATE',(body.related_case_id,))
                    if not other_row or other_row['site_id']!=case['site_id']:fail(422,'Choose a current direct candidate from this site and window.')
                    locked[cid]=other_row
            current=locked[str(case_id)];other=locked[str(body.related_case_id)]
            if str(body.related_case_id) not in {str(x['id']) for x in candidates(c,current)}:fail(422,'Choose a current direct candidate from this site and window.')
            exists=one(c,'SELECT id FROM case_links WHERE (case_id=%s AND related_case_id=%s) OR (case_id=%s AND related_case_id=%s)',(case_id,body.related_case_id,body.related_case_id,case_id))
            if exists:fail(409,'These observations are already directly linked.')
            lid=ident();c.execute('INSERT INTO case_links(id,tenant_id,site_id,case_id,related_case_id,actor_id,reason) VALUES(%s,%s,%s,%s,%s,%s,%s)',(lid,u['tenant_id'],current['site_id'],case_id,body.related_case_id,u['id'],body.reason))
            current['version']+=1;c.execute('UPDATE cases SET version=%s WHERE id=%s',(current['version'],case_id));event(c,u,current,'related_observation_linked',body.model_dump(mode='json'))
            other['version']+=1;c.execute('UPDATE cases SET version=%s WHERE id=%s',(other['version'],body.related_case_id));event(c,u,other,'related_observation_linked',{'case_id':str(case_id),'related_case_id':str(body.related_case_id),'reason':body.reason})
            return {'id':lid,'case_version':current['version'],'related_case_version':other['version']}
        result=command(c,u,request,body.model_dump(mode='json'),perform)
    return {'data':result}

def priority_score(visual,location_usable,nearby,independent,age,corroboration,as_of):
    values={'V':visual,'N':nearby,'R':None if independent is None else min(1,max(0,independent-1)/3),'A':min(1,max(0,age)/24),'C':corroboration};weights={'V':30,'N':25,'R':20,'A':15,'C':10}
    low=sum(weights[k]*(v or 0) for k,v in values.items());high=sum(weights[k]*(1 if v is None else v) for k,v in values.items());rnd=lambda x:math.floor(x+0.5)
    score=rnd(low) if abs(low-high)<1e-8 and visual is not None and location_usable else None
    return {'rule_version':'inspection-v1','as_of':as_of,'components':values,'lower':rnd(low),'upper':rnd(high),'score':score,'band':'needs_review' if visual is None or not location_usable or score is None else 'inspect_first' if score>=70 else 'routine' if score>=40 else 'lower','limitations':'Inspection order heuristic; not AQI, a health probability, safe air or proof of a violation.'}
class PriorityReview(Explain):
    expected_version:int=Field(ge=1)
    verified_distance_m:float|None=Field(default=None,ge=0,le=1000000)
    sensitive_place_source:str=Field(default='',max_length=500)
    corroboration:float|None=Field(default=None,ge=0,le=1)
    corroboration_source:str=Field(default='',max_length=500)
    override_band:str|None=Field(default=None,pattern='^(inspect_first|routine|lower)$')
    @model_validator(mode='after')
    def provenance(self):
        if self.verified_distance_m is not None and not self.sensitive_place_source.strip():raise ValueError('Verified proximity requires source provenance.')
        if self.corroboration is not None and not self.corroboration_source.strip():raise ValueError('Corroboration requires source provenance.')
        return self
def priority_context(c,case,as_of):
    case_id=case['id']
    report=resource(c,'reports',case['primary_report_id'])
    history=rows(c,'SELECT id,inputs,reason,created_at FROM priority_reviews WHERE case_id=%s AND created_at<=%s ORDER BY created_at DESC,id DESC LIMIT 30',(case_id,as_of));inputs=history[0]['inputs'] if history else {}
    # Location-quality uncertainty is retained; verified proximity can populate N independently of raw GPS.
    gps_usable=report['location'] is not None and report['accuracy_m'] is not None and report['accuracy_m']<=250
    distance=inputs.get('verified_distance_m')
    verified_proximity=distance is not None and bool(str(inputs.get('sensitive_place_source') or '').strip())
    usable=gps_usable or verified_proximity
    count=None
    if gps_usable and feature_flags(c,case['site_id'])['related_observations']:
        count=one(c,"SELECT LEAST(count(DISTINCT r.reporter_id), count(DISTINCT COALESCE((SELECT min(m.sha256) FROM media_assets m WHERE m.report_id=r.id AND m.sha256 IS NOT NULL AND m.purpose='source'),r.reporter_id::text))) n FROM reports r JOIN reports s ON s.id=%s WHERE r.site_id=%s AND r.received_at<=%s AND r.location IS NOT NULL AND r.accuracy_m<=250 AND ST_DWithin(r.location,s.location,250) AND abs(extract(epoch FROM r.observed_at-s.observed_at))<=86400",(report['id'],case['site_id'],as_of))['n']
    nearby=max(0,1-distance/500) if verified_proximity else None
    result=priority_score({'relevant':1,'uncertain':.5,'not_relevant':0}.get(case['visual_relevance']),usable,nearby,count,(as_of-report['received_at']).total_seconds()/3600,inputs.get('corroboration'),as_of)
    return {**result,'override_band':inputs.get('override_band'),'history':history}

@router.get('/cases/{case_id}/priority')
def priority(case_id:uuid.UUID,u=Depends(actor)):
    with transaction(u['tenant_id']) as c:
        case=resource(c,'cases',case_id);enabled(c,u,case['site_id'],'priority_rules');result=priority_context(c,case,datetime.now(timezone.utc))
    return {'data':safe(result)}

@router.post('/cases/{case_id}/priority')
def review_priority(case_id:uuid.UUID,body:PriorityReview,request:Request,u=Depends(actor)):
    with transaction(u['tenant_id']) as c:
        case=resource(c,'cases',case_id);enabled(c,u,case['site_id'],'priority_rules')
        def perform():
            current=lock_case(c,case_id,body.expected_version);pid=ident();baseline=priority_context(c,current,datetime.now(timezone.utc));inputs={**body.model_dump(mode='json'),'source_score':safe({k:v for k,v in baseline.items() if k!='history'})};c.execute('INSERT INTO priority_reviews(id,tenant_id,site_id,case_id,actor_id,inputs,reason) VALUES(%s,%s,%s,%s,%s,%s,%s)',(pid,u['tenant_id'],current['site_id'],case_id,u['id'],Jsonb(inputs),body.reason));current['version']+=1;c.execute('UPDATE cases SET version=%s WHERE id=%s',(current['version'],case_id));event(c,u,current,'priority_context_reviewed',body.model_dump(mode='json'));return {'id':pid,'case_version':current['version']}
        result=command(c,u,request,body.model_dump(mode='json'),perform)
    return {'data':result}
@router.get('/cases/{case_id}/visual-cues')
def visual_cues(case_id:uuid.UUID,u=Depends(actor)):
    with transaction(u['tenant_id']) as c:
        case=resource(c,'cases',case_id);enabled(c,u,case['site_id'],'visual_cue_ai')
    return {'data':{'state':'unavailable','model_version':None,'suggestions':[],'reason':'No evaluated, licensed local model is configured. Continue human review.','limitations':'Photos do not measure concentration or establish cargo, source ownership or a violation.'}}

@router.get('/sites/{site_id}/priority-queue')
def priority_queue(site_id:uuid.UUID,status:str|None=None,received_from:date|None=None,received_to:date|None=None,tz:str|None=None,cursor:uuid.UUID|None=None,as_of:datetime|None=None,u=Depends(actor)):
    now=datetime.now(timezone.utc)
    if as_of and (not as_of.tzinfo or as_of>now or as_of<now-timedelta(minutes=5)):fail(409,'Priority view expired. Refresh its first page.')
    provided_as_of=as_of is not None
    as_of=as_of or now
    start_at,end_at=date_bounds(received_from,received_to,tz)
    unfiltered=status is None and received_from is None and received_to is None
    effective_status='active' if unfiltered else status
    with transaction(u['tenant_id']) as c:
        enabled(c,u,site_id,'priority_rules')
        if cursor:
            if not provided_as_of:fail(409,'Priority queue changed. Refresh its first page.')
            changed=one(c,
                "SELECT EXISTS(SELECT 1 FROM priority_reviews pr JOIN cases ca ON ca.id=pr.case_id JOIN reports r ON r.id=ca.primary_report_id WHERE pr.site_id=%s AND r.received_at<=%s AND pr.created_at>%s)"
                " OR EXISTS(SELECT 1 FROM case_links cl WHERE cl.site_id=%s AND cl.created_at>%s)"
                " OR EXISTS(SELECT 1 FROM case_events ce JOIN cases ca ON ca.id=ce.case_id JOIN reports r ON r.id=ca.primary_report_id WHERE ca.site_id=%s AND r.received_at<=%s AND ce.occurred_at>%s AND ce.event_type<>'report_received')"
                " OR EXISTS(SELECT 1 FROM media_assets m JOIN cases ca ON ca.primary_report_id=m.report_id JOIN reports r ON r.id=ca.primary_report_id WHERE ca.site_id=%s AND r.received_at<=%s AND m.created_at>%s)"
                " OR EXISTS(SELECT 1 FROM site_config_publications WHERE site_id=%s AND published_at>%s) AS changed",
                (site_id,as_of,as_of,site_id,as_of,site_id,as_of,as_of,site_id,as_of,as_of,site_id,as_of),
            )['changed']
            if changed:fail(409,'Priority queue changed. Refresh its first page.')
        if effective_status=='active':
            status_clause="c.status NOT IN ('closed','unsupported')"
            status_args=()
        else:
            status_clause="(%s::text IS NULL OR c.status=%s)"
            status_args=(effective_status,effective_status)
        bounded_default=effective_status=='active' and received_from is None and received_to is None
        order_and_limit="ORDER BY r.received_at DESC,c.id DESC LIMIT 200" if bounded_default else "ORDER BY r.received_at,c.id LIMIT 201"
        data=rows(c,f"SELECT c.*,r.landmark_text,r.category,r.observed_at,r.received_at,r.config_revision FROM cases c JOIN reports r ON r.id=c.primary_report_id WHERE c.site_id=%s AND {status_clause} AND (%s::timestamptz IS NULL OR r.received_at>=%s) AND (%s::timestamptz IS NULL OR r.received_at<%s) AND r.received_at<=%s {order_and_limit}",(site_id,*status_args,start_at,start_at,end_at,end_at,as_of))
        if not bounded_default and len(data)>200:fail(422,'Priority calculation is bounded to 200 cases. Narrow the dates or case state.')
        for item in data:
            item['priority']=priority_context(c,item,as_of)
            item['tasks']=rows(c,'SELECT t.id,t.assignee_id,t.kind,t.status,t.due_at,u.display_name assignee_name FROM tasks t JOIN users u ON u.id=t.assignee_id WHERE t.case_id=%s AND t.created_at<=%s ORDER BY t.created_at',(item['id'],as_of))
            item['media']=rows(c,'SELECT id,state,purpose FROM media_assets WHERE report_id=%s AND created_at<=%s',(item['primary_report_id'],as_of))
            cfg=configuration(c,site_id,item['config_revision'])['configuration'];item['category_label']=next((x['label'] for x in cfg['categories'] if x['code']==item['category']),item['category'])
        ranks={'inspect_first':0,'needs_review':1,'routine':2,'lower':3}
        data.sort(key=lambda x:(ranks[x['priority']['override_band'] or x['priority']['band']],0 if any(t['due_at']<as_of and t['status'] not in ('accepted','submitted') for t in x['tasks']) else 1,x['received_at'],str(x['id'])))
        if cursor:
            index=next((i for i,x in enumerate(data) if x['id']==cursor),None)
            if index is None:fail(409,'Priority queue changed. Refresh its first page.')
            data=data[index+1:]
    return {'data':safe(data[:20]),'next_cursor':str(data[19]['id']) if len(data)>20 else None,'as_of':as_of.isoformat(),'refresh_policy':'Explicit refresh after case changes; as-of time frozen for up to five minutes.'}