"""Immutable proposals + explicit site-owner publication; revision 1 is M0 policy."""
from copy import deepcopy
from datetime import datetime,timezone,timedelta
from uuid import UUID
from fastapi import APIRouter,Depends,Request
from psycopg.types.json import Jsonb
from .db import transaction,one,rows
from .models import ConfigurationProposal,ConfigurationPublish
from .security import actor,require_capability,fail,command,ident,safe

DEFAULT={'categories':[{'code':'dust_event','label':'Suspected dust event'},{'code':'road_condition','label':'Road condition'},{'code':'other','label':'Other observation'}],
 'action_types':[{'code':'road_cleaning_recorded','label':'Road cleaning recorded'},{'code':'suppression_activity_recorded','label':'Suppression activity recorded'},{'code':'monitoring_requested','label':'Monitoring requested'},{'code':'referral_recorded','label':'Referral recorded'}],
 'inspection_due_hours':24,'mitigation_due_hours':48,'response_contact':''}
router=APIRouter(prefix='/api/v1/sites')

def configuration(c,site,version=None):
    if version is None:
        published=one(c,'SELECT max(version) AS version FROM site_config_publications WHERE site_id=%s',(site,))
        version=published['version'] or 1
    if version==1:return {'version':1,'configuration':deepcopy(DEFAULT)}
    found=one(c,'SELECT v.version,v.configuration FROM site_config_versions v JOIN site_config_publications p USING(site_id,version) WHERE v.site_id=%s AND v.version=%s',(site,version))
    if not found:fail(422,'Configuration revision is not published for this site. Refresh configuration; your draft is retained.')
    return found

def validate_choice(c,site,kind,value,version=None):
    cfg=configuration(c,site,version or 1)
    if value not in {x['code'] for x in cfg['configuration'][kind]}:fail(422,'This choice is not approved in the saved site configuration revision.')
    return cfg['version']

def audit(c,u,site,action,resource):
    c.execute('INSERT INTO audit_events(id,tenant_id,actor_id,action,resource_id,request_id) VALUES(%s,%s,%s,%s,%s,%s)',(ident(),u['tenant_id'],u['id'],action,resource,u['request'].state.request_id))

def lock_and_check(c,u,site,capability):
    require_capability(u,site,capability)
    c.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',('config:'+str(site),))
    if capability=='settings.approve':
        found=one(c,'SELECT 1 FROM site_config_owners o JOIN sites s ON s.id=o.site_id JOIN memberships m ON m.site_id=o.site_id AND m.user_id=o.user_id AND m.active WHERE o.site_id=%s AND o.user_id=%s AND o.active AND s.active',(site,u['id']))
    else:found=one(c,"SELECT 1 FROM memberships m JOIN sites s ON s.id=m.site_id WHERE m.site_id=%s AND m.user_id=%s AND m.role='tenant_admin' AND m.active AND s.active",(site,u['id']))
    if not found:fail(403,'Configuration permission was revoked. Refresh your session.')

@router.get('/{site_id}/configuration')
def get_configuration(site_id:UUID,request:Request,u=Depends(actor)):
    require_capability(u,site_id,'settings.read')
    with transaction(u['tenant_id']) as c:
        current=configuration(c,site_id)
        proposals=rows(c,'SELECT version,base_version,configuration,actor_id,reason,created_at FROM site_config_versions WHERE site_id=%s ORDER BY version DESC LIMIT 30',(site_id,))
        publications=rows(c,'SELECT version,prior_version,actor_id,reason,published_at FROM site_config_publications WHERE site_id=%s ORDER BY version DESC LIMIT 30',(site_id,))
    return {'data':safe({**current,'proposals':proposals,'publications':publications}),'request_id':request.state.request_id}

@router.post('/{site_id}/configuration/proposals')
def propose(site_id:UUID,body:ConfigurationProposal,request:Request,u=Depends(actor)):
    with transaction(u['tenant_id']) as c:
        lock_and_check(c,u,site_id,'settings.write')
        def perform():
            current=configuration(c,site_id)
            if body.expected_version!=current['version']:fail(409,'Published configuration changed. Refresh and review before proposing again.')
            version=one(c,'SELECT GREATEST(COALESCE(max(version),1)+1,2) AS version FROM site_config_versions WHERE site_id=%s',(site_id,))['version']
            c.execute('INSERT INTO site_config_versions(tenant_id,site_id,version,base_version,configuration,actor_id,reason) VALUES(%s,%s,%s,%s,%s,%s,%s)',(u['tenant_id'],site_id,version,current['version'],Jsonb(body.configuration.model_dump()),u['id'],body.reason))
            audit(c,u,site_id,'configuration_proposed',site_id)
            return {'version':version,'base_version':current['version'],'status':'awaiting_owner_approval'}
        result=command(c,u,request,body.model_dump(mode='json'),perform)
    return {'data':safe(result),'request_id':request.state.request_id}

@router.post('/{site_id}/configuration/{version}/publish')
def publish(site_id:UUID,version:int,body:ConfigurationPublish,request:Request,u=Depends(actor)):
    with transaction(u['tenant_id']) as c:
        lock_and_check(c,u,site_id,'settings.approve')
        def perform():
            current=configuration(c,site_id)
            proposal=one(c,'SELECT * FROM site_config_versions WHERE site_id=%s AND version=%s',(site_id,version))
            if not proposal:fail(404,'Configuration proposal is not available.')
            if body.expected_version!=current['version'] or proposal['base_version']!=current['version']:fail(409,'Configuration changed. Create a fresh proposal from the current revision.')
            c.execute('INSERT INTO site_config_publications(tenant_id,site_id,version,prior_version,actor_id,reason) VALUES(%s,%s,%s,%s,%s,%s)',(u['tenant_id'],site_id,version,current['version'],u['id'],body.reason))
            audit(c,u,site_id,'configuration_published',site_id)
            return {'version':version,'status':'published','prior_version':current['version']}
        result=command(c,u,request,body.model_dump(mode='json'),perform)
    return {'data':safe(result),'request_id':request.state.request_id}
