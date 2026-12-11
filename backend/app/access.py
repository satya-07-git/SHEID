"""E15 membership administration for existing invited accounts; no identity provisioning.

All commands are site-scoped, versioned, reasoned, replay-safe and audited atomically.
An administrator cannot change their own operational privileges through this API.
"""
from uuid import UUID
from fastapi import APIRouter, Depends, Request
from .db import transaction, one, rows
from .models import MembershipChange
from .permissions import ROLE_CAPABILITIES, ROLE_LABELS
from .security import actor, require_capability, fail, ident, safe, command

router = APIRouter(prefix='/api/v1/access')

def envelope(data, request):
    return {'data':safe(data),'request_id':request.state.request_id}

def admin_site(c, u, site_id):
    require_capability(u, site_id, 'access.manage')
    site=one(c,'SELECT id,name FROM sites WHERE id=%s AND tenant_id=%s AND active',(site_id,u['tenant_id']))
    if not site:fail(404,'Site not available.')
    return site

@router.get('/policy')
def policy(site_id:UUID,request:Request,u=Depends(actor)):
    require_capability(u,site_id,'settings.read')
    with transaction(u['tenant_id']) as c:
        site=one(c,'SELECT id,name FROM sites WHERE id=%s AND active',(site_id,))
        if not site:fail(404,'Site not available.')
    return envelope({'site':site,'users':[],'history':[],'roles':[{'role':r,'label':ROLE_LABELS[r],'capabilities':sorted(cs)} for r,cs in ROLE_CAPABILITIES.items()]},request)

@router.get('')
def directory(request:Request,site_id:UUID,q:str='',cursor:UUID|None=None,u=Depends(actor)):
    if len(q)>200:fail(422,'Search must be at most 200 characters.')
    with transaction(u['tenant_id']) as c:
        site=admin_site(c,u,site_id)
        # Explicit tenant predicates: identity lookup tables intentionally allow server reads.
        users=rows(c,"SELECT id,display_name,identifier,active FROM users WHERE tenant_id=%s AND (%s='' OR strpos(lower(display_name||' '||identifier),lower(%s))>0) AND (%s::uuid IS NULL OR id>%s) ORDER BY id LIMIT 51",(u['tenant_id'],q,q,cursor,cursor))
        grants=rows(c,'SELECT user_id,role,active,version FROM memberships WHERE tenant_id=%s AND site_id=%s AND user_id=ANY(%s::uuid[]) ORDER BY role',(u['tenant_id'],site_id,[user['id'] for user in users[:50]]))
        by_user={}
        for grant in grants:
            by_user.setdefault(grant['user_id'],[]).append({k:v for k,v in grant.items() if k!='user_id'})
        for user in users[:50]:
            user['memberships']=by_user.get(user['id'],[])
            user['export_grant']=one(c,'SELECT version,active FROM site_export_grants WHERE site_id=%s AND user_id=%s ORDER BY version DESC LIMIT 1',(site_id,user['id'])) or {'version':0,'active':False}
        history=rows(c,'SELECT id,user_id,actor_id,role,active,previous_active,version,reason,occurred_at FROM membership_changes WHERE tenant_id=%s AND site_id=%s ORDER BY occurred_at DESC,id DESC LIMIT 30',(u['tenant_id'],site_id))
    return {**envelope({'site':site,'users':users[:50],'history':history,'roles':[{'role':r,'label':ROLE_LABELS[r],'capabilities':sorted(cs)} for r,cs in ROLE_CAPABILITIES.items()]},request),'next_cursor':str(users[49]['id']) if len(users)>50 else None}

@router.post('/memberships')
def change_membership(body:MembershipChange,request:Request,u=Depends(actor)):
    with transaction(u['tenant_id']) as c:
        admin_site(c,u,body.site_id)
        if str(body.user_id)==str(u['id']):fail(403,'A different site administrator must change your access. Self-promotion and self-revocation are not permitted.')
        # Serialize this site's administration before rechecking authority. Concurrent
        # revocation cannot be bypassed by an actor snapshot resolved before this lock.
        c.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',('access:'+str(body.site_id),))
        if not one(c,"SELECT 1 FROM memberships WHERE tenant_id=%s AND site_id=%s AND user_id=%s AND role='tenant_admin' AND active",(u['tenant_id'],body.site_id,u['id'])):
            fail(403,'Your site administration access was revoked. Refresh your session.')
        def perform():
            target=one(c,'SELECT id,active FROM users WHERE id=%s AND tenant_id=%s',(body.user_id,u['tenant_id']))
            if not target:fail(404,'Invited account is not available in this organization.')
            if body.active and not target['active']:fail(409,'This identity is disabled. Restore it through the identity administrator first.')
            old=one(c,'SELECT active,version FROM memberships WHERE tenant_id=%s AND user_id=%s AND site_id=%s AND role=%s FOR UPDATE',(u['tenant_id'],body.user_id,body.site_id,body.role))
            if body.expected_version!=(old['version'] if old else 0):fail(409,'Membership changed. Refresh and review the current access before retrying.')
            if not old and not body.active:fail(409,'There is no membership to revoke.')
            version=(old['version'] if old else 0)+1
            if old:
                c.execute('UPDATE memberships SET active=%s,version=%s WHERE tenant_id=%s AND user_id=%s AND site_id=%s AND role=%s',(body.active,version,u['tenant_id'],body.user_id,body.site_id,body.role))
            else:
                c.execute('INSERT INTO memberships(tenant_id,user_id,site_id,role,active,version) VALUES(%s,%s,%s,%s,%s,%s)',(u['tenant_id'],body.user_id,body.site_id,body.role,body.active,version))
            change=ident()
            c.execute('INSERT INTO membership_changes(id,tenant_id,site_id,user_id,actor_id,role,active,previous_active,version,reason) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)',(change,u['tenant_id'],body.site_id,body.user_id,u['id'],body.role,body.active,old['active'] if old else None,version,body.reason))
            c.execute('INSERT INTO audit_events(id,tenant_id,actor_id,action,resource_id,request_id) VALUES(%s,%s,%s,%s,%s,%s)',(ident(),u['tenant_id'],u['id'],'membership_granted' if body.active else 'membership_revoked',change,request.state.request_id))
            return {'change_id':change,'user_id':body.user_id,'site_id':body.site_id,'role':body.role,'active':body.active,'version':version}
        result=command(c,u,request,body.model_dump(mode='json'),perform)
    return envelope(result,request)
