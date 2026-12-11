"""Explicitly bind a verified Supabase identity to an existing SHIELD actor UUID.

Existing memberships and report authorship are retained. Never infer roles from email or JWT metadata.
"""
import argparse,os,uuid
from datetime import datetime,timezone
import psycopg

def bind(connection,actor_id,auth_id):
    account=connection.execute('SELECT id,email,email_confirmed_at,is_anonymous,banned_until,deleted_at FROM auth.users WHERE id=%s',(auth_id,)).fetchone()
    if not account or not account[2] or account[3] or (account[4] and account[4]>datetime.now(timezone.utc)) or account[5]:raise ValueError('Use an active, confirmed, non-anonymous Supabase identity.')
    current=connection.execute('SELECT auth_user_id FROM shield.users WHERE id=%s AND active FOR UPDATE',(actor_id,)).fetchone()
    if not current or (current[0] and current[0]!=auth_id):raise ValueError('Actor is absent, inactive or already linked to another identity.')
    connection.execute('UPDATE shield.users SET auth_user_id=%s,identifier=%s,password_hash=%s WHERE id=%s',(auth_id,account[1],'supabase-managed',actor_id))
    bound=connection.execute('SELECT auth_user_id FROM shield.users WHERE id=%s',(actor_id,)).fetchone()
    if not bound or bound[0]!=auth_id:raise RuntimeError('Identity binding verification failed.')

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--actor-id',required=True,type=uuid.UUID);parser.add_argument('--auth-user-id',required=True,type=uuid.UUID);args=parser.parse_args()
    try:
        with psycopg.connect(os.environ['SUPABASE_ADMIN_DATABASE_URL']) as connection:bind(connection,args.actor_id,args.auth_user_id)
    except Exception:raise SystemExit('Identity binding failed. Verify both UUIDs and existing memberships; no role was granted.') from None
    print('Verified identity bound. Existing actor UUID, reports and memberships preserved.')
