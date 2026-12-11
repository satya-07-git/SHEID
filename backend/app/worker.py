"""Bounded private-media jobs. Lease ownership fences both authoritative rows and object pointers."""
import hashlib,os,time,uuid,warnings
from io import BytesIO
from pathlib import Path
from PIL import Image,ImageOps,UnidentifiedImageError
from .db import transaction,one,rows,ROOT
from .object_store import configured_store,LocalObjects
TENANTS=[uuid.uuid5(uuid.NAMESPACE_URL,'shield-demo/'+n) for n in ['sammarth','other']]
MEDIA=Path(os.environ.get('MEDIA_ROOT',ROOT/'.runtime/media'));MEDIA.mkdir(parents=True,exist_ok=True)
OBJECTS=configured_store(MEDIA)
Image.MAX_IMAGE_PIXELS=20_000_000

def claim(tenant):
    with transaction(tenant) as c:
        row=one(c,"SELECT * FROM jobs WHERE (status='pending' OR (status='running' AND locked_until<now())) AND attempts<5 AND available_at<=now() ORDER BY available_at,id FOR UPDATE SKIP LOCKED LIMIT 1")
        if not row:return None
        token=uuid.uuid4()
        c.execute("UPDATE jobs SET status='running',attempts=attempts+1,lease_token=%s,locked_until=now()+interval '30 seconds' WHERE id=%s",(token,row['id']))
        row.update(lease_token=token,attempts=row['attempts']+1)
        return row

def publish(job,success,key=None,sha=None,error=None):
    with transaction(job['tenant_id']) as c:
        current=one(c,"SELECT * FROM jobs WHERE id=%s AND status='running' AND lease_token=%s AND locked_until>now() FOR UPDATE",(job['id'],job['lease_token']))
        if not current:return False
        c.execute('UPDATE media_assets SET state=%s,derivative_key=%s,sha256=%s,rejection_reason=%s WHERE id=%s',('ready' if success else 'rejected',key,sha,error,current['media_id']))
        c.execute("UPDATE jobs SET status=%s,locked_until=NULL,last_error_code=%s WHERE id=%s",('completed' if success else 'failed',None if success else 'invalid_media',job['id']))
        return True

def retry(job):
    with transaction(job['tenant_id']) as c:
        current=one(c,"SELECT * FROM jobs WHERE id=%s AND status='running' AND lease_token=%s AND locked_until>now() FOR UPDATE",(job['id'],job['lease_token']))
        if not current:return False
        exhausted=current['attempts']>=5
        c.execute("UPDATE jobs SET status=%s,available_at=now()+interval '5 seconds',last_error_code='transient_worker_failure',locked_until=NULL WHERE id=%s",('failed' if exhausted else 'pending',job['id']))
        if exhausted:c.execute("UPDATE media_assets SET state='rejected',rejection_reason='Processing exhausted retries. Replace the photo; report metadata is retained.' WHERE id=%s",(current['media_id'],))
        return True

def process(job):
    output=None;publication_attempted=False
    try:
        with transaction(job['tenant_id']) as c:m=one(c,'SELECT * FROM media_assets WHERE id=%s',(job['media_id'],))
        data=OBJECTS.read(m['object_key'])
        if len(data)!=m['size_bytes'] or len(data)>5242880:raise ValueError('Photo size failed validation.')
        sha=hashlib.sha256(data).hexdigest()
        if m['claimed_sha256'] and sha!=m['claimed_sha256']:raise ValueError('Photo checksum differs from the reserved input.')
        with warnings.catch_warnings():
            warnings.simplefilter('error',Image.DecompressionBombWarning)
            try:
                with Image.open(BytesIO(data)) as im:
                    if im.format not in ['JPEG','PNG'] or Image.MIME[im.format]!=m['mime']:raise ValueError('Photo bytes do not match the permitted file format.')
                    im.verify()
                with Image.open(BytesIO(data)) as im:
                    im=ImageOps.exif_transpose(im).convert('RGB');im.thumbnail((1600,1600))
            except (OSError,SyntaxError,EOFError) as exc:raise ValueError('Photo decoding failed.') from exc
            output=str(job['id'])+'-'+str(job['lease_token'])+'.jpg'
            rendered=BytesIO();im.save(rendered,'JPEG',quality=82)
            OBJECTS.write(output,rendered.getvalue(),'image/jpeg')
        # Keep attempt bytes after any publication attempt: a lost COMMIT reply
        # can still mean the pointer is committed. Later orphan collection is safe.
        publication_attempted=True
        publish(job,True,output,sha)
    except (ValueError,UnidentifiedImageError,Image.DecompressionBombError,Image.DecompressionBombWarning) as exc:
        if output and not publication_attempted:OBJECTS.delete(output)
        publish(job,False,error='Photo could not be validated. Replace it with a valid JPEG or PNG.')
    except Exception:
        if output and not publication_attempted:OBJECTS.delete(output)
        retry(job)
        raise

def repair(tenant):
    with transaction(tenant) as c:
        c.execute("UPDATE jobs SET status='failed',last_error_code='retry_exhausted' WHERE status='running' AND locked_until<now() AND attempts>=5")
        c.execute("UPDATE media_assets SET state='rejected',rejection_reason='Processing exhausted retries. Replace the photo; report metadata is retained.' WHERE state='quarantined' AND EXISTS(SELECT 1 FROM jobs WHERE jobs.media_id=media_assets.id AND jobs.status='failed')")
        c.execute("UPDATE media_assets SET state='expired' WHERE state IN ('reserved','uploading') AND created_at<now()-interval '24 hours'")
def sweep(tenant,deadline=None):
    repair(tenant)
    deadline=deadline if deadline is not None else time.monotonic()+8
    with transaction(tenant) as c:
        expired=rows(c,"SELECT id,size_bytes FROM media_assets WHERE state='expired' AND upload_parts_cleaned_at IS NULL ORDER BY created_at,id LIMIT 24")
    for asset in expired:
        complete=True
        for offset in range(0,asset['size_bytes'],3145728):
            if time.monotonic()>=deadline:return
            try:OBJECTS.delete(str(asset['id'])+'-part-'+str(offset)+'.upload')
            except OSError:complete=False;break
        if complete:
            with transaction(tenant) as c:
                c.execute("UPDATE media_assets SET upload_parts_cleaned_at=now() WHERE id=%s AND state='expired'",(asset['id'],))
    if time.monotonic()>=deadline:return
    # Hosted objects use attempt-specific keys. No cross-tenant remote bucket sweep.
    if not isinstance(OBJECTS,LocalObjects):return
    # Collect all configured tenant references before removing old attempt/orphan objects.
    referenced=set()
    with transaction() as c:tenants=[row['id'] for row in rows(c,'SELECT id FROM tenants ORDER BY id')]
    for scope in tenants:
        if time.monotonic()>=deadline:return
        with transaction(scope) as c:
            referenced.update(r['key'] for r in rows(c,"SELECT object_key AS key FROM media_assets WHERE state<>'expired' UNION SELECT derivative_key AS key FROM media_assets WHERE derivative_key IS NOT NULL") if r['key'])
    for file in MEDIA.iterdir():
        if time.monotonic()>=deadline:return
        if file.is_file() and file.name not in referenced and time.time()-file.stat().st_mtime>72*3600:
            file.unlink(missing_ok=True)

def tenant_ids():
    # The local demo loop excludes disposable lease-test tenants. Hosted mode
    # discovers actual tenants instead of carrying the original demo allowlist.
    if os.environ.get('AUTH_MODE')!='supabase' and os.environ.get('SHIELD_LOCAL_DEMO')=='1':return TENANTS
    with transaction() as c:return [row['id'] for row in rows(c,'SELECT id FROM tenants ORDER BY id')]

def once():
    did=False
    tenants=tenant_ids()
    for t in tenants:
        j=claim(t)
        if j:process(j);did=True
    return did
if __name__=='__main__':
    ticks=0
    while True:
        try:
            if not once():time.sleep(.4)
            ticks+=1
            if ticks%300==0:
                for t in tenant_ids():sweep(t)
        except Exception:
            print('Worker transient failure; durable job retained.',flush=True);time.sleep(2)
