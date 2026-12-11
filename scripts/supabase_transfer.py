"""Verified copy into an empty or explicitly validated owner-bootstrap schema.

Does not delete source data, transfer local sessions, provision Auth users, or switch runtime.
Credentials are read from environment and never printed.
"""
import argparse
import hashlib
import json
import os
import uuid
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import psycopg
from psycopg import sql
from backend.app.object_store import LocalObjects,SupabaseObjects

TABLES=['tenants','sites','users','memberships','membership_changes','invitations','invitation_events','site_config_owners','site_config_versions','site_config_publications','devices','reports','cases','tasks','results','media_assets','evidence_links','case_events','audit_events','sync_operations','jobs','change_log','site_export_grants','private_exports','case_links','priority_reviews']

def owner_bootstrap(source,target,auth_id):
    """Allow only the explicitly selected owner's pristine onboarding records."""
    owner=target.execute('SELECT id,tenant_id,identifier,active FROM shield.users WHERE auth_user_id=%s',(auth_id,)).fetchone()
    if not owner or not owner[3] or target.execute('SELECT count(*) FROM shield.users').fetchone()[0]!=1:
        raise RuntimeError('Expected a single active onboarding owner.')
    actor,tenant,email,_=owner
    if source.execute('SELECT 1 FROM public.users WHERE id=%s OR identifier=%s',(actor,email)).fetchone():
        raise RuntimeError('Owner conflicts with a source actor; reconcile explicitly.')
    memberships=target.execute('SELECT tenant_id,user_id,site_id,role,active FROM shield.memberships').fetchall()
    if len(memberships)!=2 or {r[3] for r in memberships}!={'reviewer','tenant_admin'} or len({r[2] for r in memberships})!=1 or any(r[0]!=tenant or r[1]!=actor or not r[4] for r in memberships):
        raise RuntimeError('Unexpected onboarding memberships.')
    site=memberships[0][2]
    baseline={}
    for table in TABLES:
        n=target.execute(sql.SQL('SELECT count(*) FROM shield.{}').format(sql.Identifier(table))).fetchone()[0]
        baseline[table]=n
        if table in ('tenants','sites'):
            records=target.execute(sql.SQL('SELECT to_jsonb(t) FROM shield.{} t').format(sql.Identifier(table))).fetchall()
            expected_id=tenant if table=='tenants' else site
            if len(records)!=1 or records[0][0]['id']!=str(expected_id):raise RuntimeError('Unexpected onboarding reference records.')
            original=source.execute(sql.SQL('SELECT to_jsonb(t) FROM public.{} t WHERE id=%s').format(sql.Identifier(table)),(expected_id,)).fetchone()
            if not original or original[0]!=records[0][0]:raise RuntimeError('Onboarding reference differs from source.')
        elif table=='audit_events':
            records=target.execute('SELECT id,actor_id,action FROM shield.audit_events').fetchall()
            if len(records)!=1 or records[0][1]!=actor or records[0][2]!='owner_onboarding' or source.execute('SELECT 1 FROM public.audit_events WHERE id=%s',(records[0][0],)).fetchone():
                raise RuntimeError('Unexpected onboarding audit trail.')
        elif table not in ('users','memberships') and n:
            raise RuntimeError('Target contains application data; reconcile before transfer.')
    return baseline

def transfer(source_url,target_url,store,apply=False,media_root=None,preserve_owner_auth_id=None):
    source_objects=LocalObjects(media_root or Path(__file__).resolve().parents[1]/'.runtime/media')
    with psycopg.connect(source_url) as source,psycopg.connect(target_url) as target:
        source.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        target.execute('SELECT pg_advisory_xact_lock(730195)')
        counts={name:source.execute(sql.SQL('SELECT count(*) FROM public.{}').format(sql.Identifier(name))).fetchone()[0] for name in TABLES}
        bound_auth_users=source.execute('SELECT count(*) FROM public.users WHERE auth_user_id IS NOT NULL').fetchone()[0]
        baseline={name:0 for name in TABLES}
        nonempty=any(target.execute(sql.SQL('SELECT EXISTS(SELECT 1 FROM shield.{})').format(sql.Identifier(name))).fetchone()[0] for name in TABLES)
        if preserve_owner_auth_id:
            baseline=owner_bootstrap(source,target,uuid.UUID(str(preserve_owner_auth_id)))
        elif nonempty:
            raise RuntimeError('Target is not empty. No transfer performed; reconcile the existing target first.')
        assets=source.execute("SELECT object_key,derivative_key,sha256,mime,state FROM public.media_assets WHERE state<>'expired'").fetchall()
        if any(row[4]=='ready' and not all(row[:3]) for row in assets):
            raise RuntimeError('Ready source media has incomplete recoverable metadata.')
        checksums={}
        for row in assets:
            if row[0] and row[2]:
                if row[0] in checksums and checksums[row[0]]!=row[2]:raise RuntimeError('Conflicting source checksums for one immutable object key.')
                checksums[row[0]]=row[2]
        originals={row[0]:(row[2],row[3]) for row in assets if row[0]}
        keys=sorted({key for row in assets for key in row[:2] if key})
        for key in keys:
            if not source_objects.exists(key):raise RuntimeError('A referenced source file is missing. Repair the source backup before transfer.')
        if not apply:return {'mode':'dry-run','source_counts':counts,'bound_auth_users':bound_auth_users,'referenced_objects':len(keys),'target_empty':not nonempty,'bootstrap_counts':baseline}
        manifest={}
        def copy_object(key):
            data=source_objects.read(key);checksum=hashlib.sha256(data).hexdigest()
            recorded_sha,mime=originals.get(key,(None,'image/jpeg'))
            if recorded_sha and checksum!=recorded_sha:
                raise RuntimeError('Source original checksum mismatch against media_assets.sha256; transfer aborted.')
            for attempt in range(3):
                try:
                    if not store.exists(key):store.write(key,data,mime)
                    if hashlib.sha256(store.read(key)).hexdigest()!=checksum:raise RuntimeError('Transferred object checksum mismatch; database copy was rolled back.')
                    return key,checksum
                except OSError:
                    if attempt==2:raise
                    # Recheck existence after an uncertain upload acknowledgement.
                    time.sleep(2**attempt)
        # Bound concurrency keeps large copies practical without unbounded buffering.
        with ThreadPoolExecutor(max_workers=6) as executor:
            for key,checksum in executor.map(copy_object,keys):
                manifest[key]=checksum
                # Keep both snapshot transactions alive during long object copies.
                source.execute('SELECT 1');target.execute('SELECT 1')
        target.execute('SET LOCAL search_path=shield,extensions,public')
        for name in TABLES:
            columns=[row[0] for row in source.execute("SELECT column_name FROM information_schema.columns WHERE table_schema='public' AND table_name=%s ORDER BY ordinal_position",(name,))]
            selected=[
                sql.SQL("'supabase-managed' AS password_hash") if name=='users' and c=='password_hash'
                else sql.SQL('NULL::uuid AS auth_user_id') if name=='users' and c=='auth_user_id'
                else sql.Identifier(c)
                for c in columns
            ]
            # Live sessions, password hashes and Auth credentials are not copied.
            query=sql.SQL('COPY (SELECT {} FROM public.{}) TO STDOUT').format(sql.SQL(',').join(selected),sql.Identifier(name))
            stage=sql.Identifier('shield_import_'+name)
            target.execute(sql.SQL('CREATE TEMP TABLE {} (LIKE shield.{}) ON COMMIT DROP').format(stage,sql.Identifier(name)))
            insert=sql.SQL('COPY {} ({}) FROM STDIN').format(stage,sql.SQL(',').join(map(sql.Identifier,columns)))
            with source.cursor().copy(query) as reader,target.cursor().copy(insert) as writer:
                for block in reader:writer.write(block)
            conflict=sql.SQL(' ON CONFLICT(id) DO NOTHING') if name in ('tenants','sites') else sql.SQL('')
            names=sql.SQL(',').join(map(sql.Identifier,columns))
            target.execute(sql.SQL('INSERT INTO shield.{} ({}) SELECT {} FROM {}{}').format(sql.Identifier(name),names,names,stage,conflict))
            extra=baseline[name] if name not in ('tenants','sites') else 0
            if target.execute(sql.SQL('SELECT count(*) FROM shield.{}').format(sql.Identifier(name))).fetchone()[0]!=counts[name]+extra:
                raise RuntimeError('Transferred row counts differ; target transaction rolled back.')
            if target.execute(sql.SQL('SELECT EXISTS(SELECT to_jsonb(i) FROM {} i EXCEPT SELECT to_jsonb(t) FROM shield.{} t)').format(stage,sql.Identifier(name))).fetchone()[0]:
                raise RuntimeError('Transferred row contents differ; target transaction rolled back.')
        # COPY preserves explicit serial IDs; advance the sequence before the first hosted write.
        sequence=target.execute("SELECT pg_get_serial_sequence('shield.change_log','id')").fetchone()[0]
        # Confirm mandatory bytes from the target metadata, not only the source loop.
        target_keys={key for row in target.execute("SELECT object_key,derivative_key FROM shield.media_assets WHERE state<>'expired'") for key in row if key}
        if target_keys!=set(manifest):raise RuntimeError('Transferred media references differ; target transaction rolled back.')
        # Sequence gaps after an exceptional COMMIT failure are harmless; never reuse IDs.
        target.execute('SELECT setval(%s::regclass,GREATEST(COALESCE(max(id),0)+1,1),false) FROM shield.change_log',(sequence,))
    return {'mode':'applied','counts_verified':counts,'bootstrap_counts_preserved':baseline,'bound_auth_users_cleared':bound_auth_users,'object_checksums_verified':len(manifest),'source_preserved':True}

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--apply',action='store_true');parser.add_argument('--preserve-owner-auth-id',type=uuid.UUID);args=parser.parse_args()
    bucket=os.environ.get('SUPABASE_STORAGE_BUCKET','shield-evidence')
    if bucket!='shield-evidence':raise SystemExit('Only the private shield-evidence bucket is supported.')
    backend=SupabaseObjects(os.environ['SUPABASE_URL'],os.environ['SUPABASE_SECRET_KEY'],bucket)
    try:result=transfer(os.environ['SOURCE_ADMIN_DATABASE_URL'],os.environ['SUPABASE_ADMIN_DATABASE_URL'],backend,args.apply,preserve_owner_auth_id=args.preserve_owner_auth_id)
    except Exception:raise SystemExit('Transfer did not complete. Source was preserved. Inspect database/storage access and the target state; no runtime was switched.') from None
    print(json.dumps(result))
