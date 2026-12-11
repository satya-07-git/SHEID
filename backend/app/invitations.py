"""Reasoned invitations; network delivery never holds a database transaction.

Recipient acceptance requires a verified provider email, live identity session,
explicit confirmation, active site and a still-authorized inviter.
"""
import os,secrets,uuid
from datetime import datetime,timezone,timedelta
from fastapi import APIRouter,Depends,Request
import httpx
from .db import transaction,one,rows
from .models import InvitationCreate,InvitationVersion
from .security import actor,require_capability,fail,ident,safe,command,check_origin,KEY
from . import supabase_auth
router=APIRouter(prefix='/api/v1')

def record(c,u,invite,action,reason=None):
    c.execute('INSERT INTO invitation_events(id,tenant_id,invitation_id,actor_id,action,version,reason) VALUES(%s,%s,%s,%s,%s,%s,%s)',(ident(),u['tenant_id'],invite['id'],u['id'],action,invite['version'],reason or invite['reason']))
    c.execute('INSERT INTO audit_events(id,tenant_id,actor_id,action,resource_id,request_id) VALUES(%s,%s,%s,%s,%s,%s)',(ident(),u['tenant_id'],u['id'],action,invite['id'],u['request'].state.request_id))

def visible(invite):
    value={k:v for k,v in invite.items() if k not in ('provider_auth_id','attempt_id')}
    if value['status']=='sending' and value.get('last_sent_at') and value['last_sent_at']<datetime.now(timezone.utc)-timedelta(minutes=2):
        value['status']='delivery_uncertain';value['last_error']='Delivery confirmation expired. Check with the recipient before explicitly retrying.'
    return value

def authorized(c,u,site):
    require_capability(u,site,'access.manage')
    if not one(c,"SELECT 1 FROM memberships m JOIN sites s ON s.id=m.site_id WHERE m.user_id=%s AND m.site_id=%s AND m.role='tenant_admin' AND m.active AND s.active",(u['id'],site)):fail(403,'Your site administration permission is no longer active.')

@router.get('/access/invitations')
def list_invitations(site_id:uuid.UUID,request:Request,q:str='',cursor:uuid.UUID|None=None,u=Depends(actor)):
    if len(q)>200:fail(422,'Invitation search is too long.')
    with transaction(u['tenant_id']) as c:
        authorized(c,u,site_id)
        anchor=one(c,'SELECT created_at,id FROM invitations WHERE id=%s AND tenant_id=%s AND site_id=%s',(cursor,u['tenant_id'],site_id)) if cursor else None
        if cursor and not anchor:fail(400,'Invitation cursor is outside this site.')
        values=rows(c,"SELECT * FROM invitations WHERE tenant_id=%s AND site_id=%s AND (%s='' OR strpos(lower(email||' '||display_name),lower(%s))>0) AND (%s::uuid IS NULL OR (created_at,id)<(%s,%s)) ORDER BY created_at DESC,id DESC LIMIT 51",(u['tenant_id'],site_id,q,q,cursor,anchor['created_at'] if anchor else None,cursor))
    return {'data':safe([visible(i) for i in values[:50]]),'next_cursor':str(values[49]['id']) if len(values)>50 else None,'request_id':request.state.request_id}

@router.post('/access/invitations',status_code=201)
def create_invitation(body:InvitationCreate,request:Request,u=Depends(actor)):
    with transaction(u['tenant_id']) as c:
        authorized(c,u,body.site_id)
        c.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))',('invite-email:'+body.email,))
        def perform():
            if one(c,'SELECT 1 FROM users WHERE lower(identifier)=%s',(body.email,)):fail(409,'This account already exists. Manage its current memberships instead.')
            if one(c,"SELECT 1 FROM invitations WHERE email=%s AND status NOT IN ('accepted','revoked')",(body.email,)):fail(409,'A pending invitation already exists for this address. Refresh or revoke it before creating another.')
            if one(c,"SELECT count(*) AS n FROM invitations WHERE tenant_id=%s AND created_at>now()-interval '1 day'",(u['tenant_id'],))['n']>=50:fail(429,'Daily invitation limit reached. Contact your coordinator.')
            invite=one(c,"INSERT INTO invitations(id,tenant_id,site_id,email,display_name,role,created_by,expires_at,reason) VALUES(%s,%s,%s,%s,%s,%s,%s,now()+interval '7 days',%s) RETURNING *",(ident(),u['tenant_id'],body.site_id,body.email,body.display_name,body.role,u['id'],body.reason))
            record(c,u,invite,'invitation_created');return visible(invite)
        result=command(c,u,request,body.model_dump(mode='json'),perform)
    return {'data':safe(result),'request_id':request.state.request_id}

def provider_invite(email):
    secret=os.environ.get('SUPABASE_SECRET_KEY','')
    origin=os.environ.get('SHIELD_PUBLIC_ORIGIN','http://127.0.0.1:4180').rstrip('/')
    if supabase_auth.AUTH_MODE!='supabase' or not secret.startswith('sb_secret_'):return None,'failed','Hosted invitation delivery is not configured.'
    try:
        response=supabase_auth.HTTP_CLIENT.post(supabase_auth.SUPABASE_URL+'/auth/v1/invite',params={'redirect_to':origin+'/auth/callback'},headers={'apikey':secret,'Authorization':'Bearer '+secret},json={'email':email},timeout=15)
    except httpx.RequestError:return None,'delivery_uncertain','Delivery confirmation was interrupted. Check with the recipient before explicitly retrying.'
    if response.status_code==429:return None,'failed','Invitation provider rate limit reached. Wait before explicitly retrying delivery.'
    if response.status_code not in (200,201):return None,'failed','Provider did not accept the invitation. Check delivery settings; an existing verified account can use Accept an invitation after sign-in.'
    try:return str(uuid.UUID(response.json()['id'])),'sent',None
    except (KeyError,ValueError):return None,'delivery_uncertain','Provider response could not be confirmed. Check delivery before retrying.'

@router.post('/access/invitations/{invitation_id}/send')
def send(invitation_id:uuid.UUID,body:InvitationVersion,request:Request,u=Depends(actor)):
    with transaction(u['tenant_id']) as c:
        invite=one(c,'SELECT * FROM invitations WHERE id=%s AND tenant_id=%s FOR UPDATE',(invitation_id,u['tenant_id']))
        if not invite:fail(404,'Invitation not available.')
        authorized(c,u,invite['site_id'])
        def claim():
            if invite['version']!=body.expected_version:fail(409,'Invitation changed. Refresh its current state.')
            if invite['status'] in ('accepted','revoked'):fail(409,'This invitation cannot be sent again.')
            if invite['expires_at']<=datetime.now(timezone.utc):fail(409,'This invitation expired. Revoke it and create a new invitation.')
            if invite['last_sent_at'] and invite['last_sent_at']>datetime.now(timezone.utc)-timedelta(seconds=60):fail(429,'Wait one minute before another explicit send attempt.')
            if invite['status']=='sending' and invite['last_sent_at']>datetime.now(timezone.utc)-timedelta(minutes=2):fail(409,'A delivery attempt is still in progress.')
            attempt=ident()
            c.execute("UPDATE invitations SET status='sending',attempt_id=%s,version=version+1,last_sent_at=now(),last_error=NULL WHERE id=%s",(attempt,invitation_id))
            invite.update(version=invite['version']+1);record(c,u,invite,'invitation_send_requested',body.reason)
            return {'attempt_id':attempt}
        claim_result=command(c,u,request,body.model_dump(mode='json'),claim)
        current=one(c,'SELECT * FROM invitations WHERE id=%s',(invitation_id,))
        # Replaying a send operation never sends another email, including after a
        # lost HTTP response. Reconciliation uses the current durable state.
        if str(current['attempt_id'])!=claim_result['attempt_id'] or current['status']!='sending':return {'data':safe(visible(current)),'request_id':request.state.request_id}
        # A replay while the first request is delivering must not duplicate it.
        if getattr(request.state,'delivery_claimed',False):fail(409,'Delivery is already in progress.')
        # Only the transaction which first inserted this replay record dispatches.
        dispatched=one(c,"SELECT 1 FROM invitation_events WHERE invitation_id=%s AND action=%s",(invitation_id,'dispatch:'+claim_result['attempt_id']))
        if dispatched:return {'data':safe(visible(current)),'request_id':request.state.request_id}
        record(c,u,current,'dispatch:'+claim_result['attempt_id'],body.reason)
    provider_id,status,error=provider_invite(current['email'])
    with transaction(u['tenant_id']) as c:
        current=one(c,'SELECT * FROM invitations WHERE id=%s FOR UPDATE',(invitation_id,))
        if str(current['attempt_id'])==claim_result['attempt_id'] and current['status']=='sending':
            c.execute('UPDATE invitations SET status=%s,provider_auth_id=%s,last_error=%s,version=version+1 WHERE id=%s',(status,provider_id,error,invitation_id))
            current=one(c,'SELECT * FROM invitations WHERE id=%s',(invitation_id,));record(c,u,current,'invitation_'+status,body.reason)
    return {'data':safe(visible(current)),'request_id':request.state.request_id}

@router.post('/access/invitations/{invitation_id}/revoke')
def revoke(invitation_id:uuid.UUID,body:InvitationVersion,request:Request,u=Depends(actor)):
    with transaction(u['tenant_id']) as c:
        invite=one(c,'SELECT * FROM invitations WHERE id=%s AND tenant_id=%s FOR UPDATE',(invitation_id,u['tenant_id']))
        if not invite:fail(404,'Invitation not available.')
        authorized(c,u,invite['site_id'])
        def perform():
            if invite['version']!=body.expected_version:fail(409,'Invitation changed. Refresh before revoking.')
            if invite['status']=='accepted':fail(409,'The recipient already accepted. Revoke their site role from Accounts.')
            c.execute("UPDATE invitations SET status='revoked',version=version+1,last_error=NULL WHERE id=%s",(invitation_id,))
            current=one(c,'SELECT * FROM invitations WHERE id=%s',(invitation_id,));record(c,u,current,'invitation_revoked',body.reason);return visible(current)
        result=command(c,u,request,body.model_dump(mode='json'),perform)
    return {'data':safe(result),'request_id':request.state.request_id}

def invitee(request):
    header=request.headers.get('authorization','');identity=supabase_auth.verified_identity(header[7:] if header.startswith('Bearer ') else '')
    with transaction() as c:
        import json
        c.execute("SELECT set_config('request.jwt.claims',%s,true)",(json.dumps({'sub':str(identity['user_id']),'session_id':str(identity['session_id'])}),))
        alive=one(c,'SELECT shield.identity_session_active(%s,%s) AS active',(identity['user_id'],identity['session_id']))
        if not alive or not alive['active']:fail(401,'This invitation session has ended. Sign in again.')
    return identity

def pending(c,identity):
    email=identity.get('email','').strip().lower()
    if not email:fail(403,'A verified invitation email is required.')
    invite=one(c,"SELECT * FROM invitations WHERE email=%s AND status NOT IN ('revoked') ORDER BY created_at DESC LIMIT 1",(email,))
    if invite:
        c.execute("SELECT set_config('app.tenant_id',%s,true)",(str(invite['tenant_id']),))
        invite=one(c,'SELECT * FROM invitations WHERE id=%s FOR UPDATE',(invite['id'],))
    if not invite or invite['status'] not in ('sent','failed','delivery_uncertain','accepted'):fail(403,'No active invitation is available for this verified email.')
    c.execute("SELECT set_config('app.tenant_id',%s,true)",(str(invite['tenant_id']),))
    if invite['status']!='accepted' and invite['expires_at']<=datetime.now(timezone.utc):fail(403,'This invitation expired. Ask your coordinator for a new one.')
    if invite['provider_auth_id'] and str(invite['provider_auth_id'])!=str(identity['user_id']):fail(403,'This invitation belongs to another verified identity.')
    if not one(c,"SELECT 1 FROM memberships m JOIN users u ON u.id=m.user_id JOIN sites s ON s.id=m.site_id WHERE m.user_id=%s AND m.site_id=%s AND m.role='tenant_admin' AND m.active AND u.active AND s.active",(invite['created_by'],invite['site_id'])):fail(403,'The invitation site or inviter is no longer active.')
    return invite

@router.get('/invitations/preview')
def preview(request:Request):
    identity=invitee(request)
    with transaction() as c:
        invite=pending(c,identity);site=one(c,'SELECT name FROM sites WHERE id=%s',(invite['site_id'],))
    return {'data':{'email':invite['email'],'role':invite['role'],'site_name':site['name'],'status':invite['status'],'csrf_token':supabase_auth.csrf_for(identity['session_id'],KEY)},'request_id':request.state.request_id}

@router.post('/invitations/accept')
def accept(request:Request):
    identity=invitee(request);check_origin(request)
    if not secrets.compare_digest(request.headers.get('x-csrf-token',''),supabase_auth.csrf_for(identity['session_id'],KEY)):fail(403,'Refresh the invitation before accepting.')
    with transaction() as c:
        invite=pending(c,identity)
        if invite['status']=='accepted':
            user=one(c,'SELECT id FROM users WHERE id=%s AND auth_user_id=%s',(invite['accepted_user_id'],identity['user_id']))
            if not user:fail(403,'This invitation was already claimed by another identity.')
            return {'data':{'accepted':True},'request_id':request.state.request_id}
        if one(c,'SELECT 1 FROM users WHERE lower(identifier)=%s OR auth_user_id=%s',(invite['email'],identity['user_id'])):fail(409,'This identity is already configured. Ask your coordinator to manage its existing roles.')
        uid=ident()
        c.execute('INSERT INTO users(id,tenant_id,identifier,display_name,password_hash,auth_user_id) VALUES(%s,%s,%s,%s,%s,%s)',(uid,invite['tenant_id'],invite['email'],invite['display_name'],'supabase-managed',identity['user_id']))
        c.execute('INSERT INTO memberships(tenant_id,user_id,site_id,role) VALUES(%s,%s,%s,%s)',(invite['tenant_id'],uid,invite['site_id'],invite['role']))
        c.execute("UPDATE invitations SET status='accepted',accepted_user_id=%s,provider_auth_id=%s,version=version+1 WHERE id=%s",(uid,identity['user_id'],invite['id']))
        invite.update(version=invite['version']+1)
        operator={'id':invite['created_by'],'tenant_id':invite['tenant_id'],'request':request};record(c,operator,invite,'invitation_accepted')
        c.execute('INSERT INTO membership_changes(id,tenant_id,site_id,user_id,actor_id,role,active,version,reason) VALUES(%s,%s,%s,%s,%s,%s,true,1,%s)',(ident(),invite['tenant_id'],invite['site_id'],uid,invite['created_by'],invite['role'],'Invitation accepted: '+invite['reason']))
    return {'data':{'accepted':True},'request_id':request.state.request_id}
