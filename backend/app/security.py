import hashlib,hmac,json,os,secrets,time,uuid
from datetime import datetime,timezone
from fastapi import HTTPException,Request
from fastapi.encoders import jsonable_encoder
from psycopg.types.json import Jsonb
from .db import transaction,one,rows
KEY=os.environ['MEDIA_SIGNING_KEY'].encode()
LOCAL=os.environ.get('SHIELD_LOCAL_DEMO')=='1'
ORIGINS=set(os.environ.get('ALLOWED_ORIGINS','http://127.0.0.1:4180,http://localhost:4180,http://127.0.0.1:5173,http://localhost:5173,http://testserver').split(','))
def fail(code,detail):raise HTTPException(code,detail)
def ident():return str(uuid.uuid4())
def safe(x):return jsonable_encoder(x)
def digest(x):return hashlib.sha256(json.dumps(safe(x),sort_keys=True,separators=(',',':')).encode()).hexdigest()
def actor(request:Request):
    token=request.cookies.get('shield_session','')
    with transaction() as c:
        u=one(c,'SELECT u.*,s.csrf FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=%s AND s.expires_at>now() AND u.active',(hashlib.sha256(token.encode()).hexdigest(),))
        if not u:fail(401,'Sign in to send. Your local records are preserved.')
        c.execute("SELECT set_config('app.tenant_id',%s,true)",(str(u['tenant_id']),))
        u['memberships']=rows(c,'SELECT m.site_id,m.role FROM memberships m JOIN sites s ON s.id=m.site_id WHERE m.user_id=%s AND m.active AND s.active',(u['id'],))
    if request.method not in ('GET','HEAD','OPTIONS'):
        if request.headers.get('origin') not in ORIGINS:fail(403,'Request origin is not allowed.')
        if not secrets.compare_digest(request.headers.get('x-csrf-token',''),u['csrf']):fail(403,'Refresh the session before sending.')
    u['request']=request
    return u

def roles(u,site):return {m['role'] for m in u['memberships'] if str(m['site_id'])==str(site)}
def operational(u,site):return roles(u,site).intersection({'reporter','inspector','contractor','reviewer'})
def require(u,site,allowed):
    if not roles(u,site).intersection(allowed):fail(403,'This action is outside your allowed site or role.')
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
    if roles(u,case['site_id']).intersection({'inspector','contractor'}) and one(c,'SELECT 1 FROM tasks WHERE case_id=%s AND assignee_id=%s',(case['id'],u['id'])):return
    fail(404,'This record is not available in your scope.')
def can_report(c,u,r):
    if r['reporter_id']==u['id'] and operational(u,r['site_id']):return
    case=one(c,'SELECT * FROM cases WHERE primary_report_id=%s',(r['id'],))
    if case:can_case(c,u,case);return
    fail(404,'This record is not available in your scope.')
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
    c.execute('UPDATE cases SET status=%s,version=%s,visual_relevance=%s,disposition=%s,proof_actor_id=%s,closure_outcome=%s,priority_override_band=%s,priority_override_reason=%s,priority_override_actor_id=%s,priority_override_at=%s WHERE id=%s',(case['status'],case['version'],case.get('visual_relevance'),case.get('disposition'),case.get('proof_actor_id'),case.get('closure_outcome'),case.get('priority_override_band'),case.get('priority_override_reason'),case.get('priority_override_actor_id'),case.get('priority_override_at'),case['id']))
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
