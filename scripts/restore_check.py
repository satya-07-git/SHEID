"""Back up and restore this isolated local demo into a disposable database; never overwrite the running database."""
import hashlib,json,os,shutil,subprocess,time,uuid
from pathlib import Path
import psycopg
from psycopg import sql
R=Path(__file__).resolve().parents[1];start=time.monotonic();backup=R/'.runtime/backups'/time.strftime('%Y%m%d-%H%M%S');backup.mkdir(parents=True)
container='shield-m0-postgres-1';dump=backup/'shield.dump'
with dump.open('wb') as out:subprocess.run(['docker','exec',container,'pg_dump','-U','shield_owner','-d','shield','-Fc'],stdout=out,check=True)
if (R/'.runtime/media').exists():shutil.copytree(R/'.runtime/media',backup/'media')
restore='shield_restore_'+uuid.uuid4().hex[:12]
url=os.environ['ADMIN_DATABASE_URL'];target=url.rsplit('/',1)[0]+'/'+restore
with psycopg.connect(url,autocommit=True) as c:c.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(restore)))
try:
 with dump.open('rb') as inp:subprocess.run(['docker','exec','-i',container,'pg_restore','-U','shield_owner','-d',restore,'--exit-on-error'],stdin=inp,check=True)
 with psycopg.connect(target,row_factory=psycopg.rows.dict_row) as c:
  counts={t:c.execute(sql.SQL('SELECT count(*) AS n FROM {}').format(sql.Identifier(t))).fetchone()['n'] for t in ['reports','cases','case_events','tasks','media_assets']}
  files=c.execute("SELECT state,object_key,derivative_key,sha256 FROM media_assets WHERE state='ready' OR (state<>'expired' AND (object_key IS NOT NULL OR derivative_key IS NOT NULL))").fetchall()
  manifest={}
  for f in files:
   if f['state']=='ready' and not (f['object_key'] and f['derivative_key'] and f['sha256']):raise RuntimeError('Ready media lacks recoverable metadata.')
   for key in [f['object_key'],f['derivative_key']]:
    if not key:continue
    restored=backup/'media'/key;live=R/'.runtime/media'/key;assert restored.is_file() and live.is_file()
    checksum=hashlib.sha256(restored.read_bytes()).hexdigest();assert checksum==hashlib.sha256(live.read_bytes()).hexdigest();manifest[key]=checksum
    if key==f['object_key'] and f['sha256']:assert checksum==f['sha256']
  (backup/'referenced-media-sha256.json').write_text(json.dumps(manifest,indent=2))
  policies=c.execute("SELECT count(*) AS n FROM pg_policies WHERE policyname='scoped'").fetchone()['n'];assert policies==22
  c.execute('SET ROLE shield_app');assert c.execute('SELECT count(*) AS n FROM reports').fetchone()['n']==0
 result={'status':'passed','scope':'Disposable local demo restore; all nonexpired referenced source/derivative objects verified; no RPO/RTO promise','counts':counts,'ready_media_verified':sum(f['state']=='ready' for f in files),'referenced_objects_verified':len(manifest),'rls_policies':policies,'duration_seconds':round(time.monotonic()-start,2),'backup':str(backup.relative_to(R))}
 (R/'.runtime/restore-result.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))
finally:
 with psycopg.connect(url,autocommit=True) as c:c.execute(sql.SQL('DROP DATABASE {}').format(sql.Identifier(restore)))
