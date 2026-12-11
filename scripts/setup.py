"""Single-source hosted schema migrations + optional isolated synthetic demo seed. Run explicitly, never at API startup."""
import argparse
import json
import os
import secrets
import sys
import uuid
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
import psycopg
from psycopg import sql
from argon2 import PasswordHasher

R = Path(__file__).resolve().parents[1]
if str(R) not in sys.path:
    sys.path.insert(0, str(R))

from scripts.pg_scram import scram_sha256_verifier

LOOPBACK_HOSTS = frozenset({'127.0.0.1', 'localhost', '::1'})
SKIP_HOSTED_SCHEDULER = ('_worker_scheduler_extensions.sql', '_harden_worker_scheduler.sql')


def uid(s):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, 'shield-demo/' + s))


def validate_local_target(admin_dsn: str, auth_mode: str | None = None) -> None:
    """Refuse non-loopback databases and Supabase mode to protect hosted environments."""
    effective_mode = (auth_mode if auth_mode is not None else os.environ.get('AUTH_MODE', 'local')).strip().lower()
    if effective_mode == 'supabase':
        raise ValueError('Refusing to run local setup when AUTH_MODE=supabase.')
    endpoint = urlsplit(admin_dsn)
    if endpoint.scheme not in ('postgres', 'postgresql') or endpoint.hostname not in LOOPBACK_HOSTS:
        raise ValueError('Refusing non-loopback ADMIN_DATABASE_URL; setup.py is for local development only.')
    params = parse_qs(endpoint.query, keep_blank_values=True)
    if 'host' in params or 'hostaddr' in params:
        raise ValueError('Libpq host/hostaddr overrides are not permitted in ADMIN_DATABASE_URL.')


def _seed_demo(c) -> None:
    password_file = R / '.runtime/demo-accounts.json'
    password = (
        json.loads(password_file.read_text(encoding='utf-8'))['password']
        if password_file.exists()
        else secrets.token_urlsafe(16)
    )
    ph = PasswordHasher()

    # FK integrity is enforced even for a superuser creating the isolated fixtures.
    for tenant in ('sammarth', 'other'):
        c.execute('INSERT INTO shield.tenants VALUES(%s,%s) ON CONFLICT DO NOTHING', (uid(tenant), tenant + ' · synthetic demo'))
    for site, tenant in [('Demo corridor A', 'sammarth'), ('Demo corridor B', 'sammarth'), ('Other organization', 'other')]:
        c.execute(
            'INSERT INTO shield.sites(id,tenant_id,name) VALUES(%s,%s,%s) ON CONFLICT DO NOTHING',
            (uid(site), uid(tenant), site + ' (fictional)'),
        )

    accounts = []
    for name, role, site, tenant in [
        ('reporter', 'reporter', 'Demo corridor A', 'sammarth'),
        ('reporter2', 'reporter', 'Demo corridor A', 'sammarth'),
        ('inspector', 'inspector', 'Demo corridor A', 'sammarth'),
        ('contractor', 'contractor', 'Demo corridor A', 'sammarth'),
        ('reviewer', 'reviewer', 'Demo corridor A', 'sammarth'),
        ('reviewer2', 'reviewer', 'Demo corridor A', 'sammarth'),
        ('wrongsite', 'inspector', 'Demo corridor B', 'sammarth'),
        ('admin', 'tenant_admin', 'Demo corridor A', 'sammarth'),
        ('unconfigured', None, 'Demo corridor A', 'sammarth'),
        ('outsider', 'reviewer', 'Other organization', 'other'),
    ]:
        c.execute(
            'INSERT INTO shield.users(id,tenant_id,identifier,display_name,password_hash) VALUES(%s,%s,%s,%s,%s) ON CONFLICT(identifier) DO NOTHING',
            (uid(name), uid(tenant), name + '@shield.demo', name.title() + ' · demo', ph.hash(password)),
        )
        if role:
            c.execute(
                'INSERT INTO shield.memberships(tenant_id,user_id,site_id,role) VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING',
                (uid(tenant), uid(name), uid(site), role),
            )
        accounts.append({'identifier': name + '@shield.demo', 'role': role, 'site': site, 'id': uid(name)})

    R.joinpath('.runtime').mkdir(exist_ok=True)
    password_file.write_text(
        json.dumps(
            {
                'notice': 'Local synthetic demo credentials only; do not deploy these accounts publicly.',
                'password': password,
                'accounts': accounts,
            },
            indent=2,
        ),
        encoding='utf-8',
    )
    password_file.chmod(0o600)


def setup(admin_dsn: str, app_password: str, worker_password: str, *, seed_demo: bool = False, auth_mode: str | None = None) -> None:
    """Apply local migrations, configure least-privilege SCRAM roles, and optionally seed demo accounts."""
    validate_local_target(admin_dsn, auth_mode=auth_mode)
    if app_password == worker_password:
        raise ValueError('APP_DB_PASSWORD and WORKER_DB_PASSWORD must be distinct.')

    role_passwords = {
        'shield_app': app_password,
        'shield_worker': worker_password,
    }

    with psycopg.connect(admin_dsn) as c:
        c.execute('SELECT pg_advisory_xact_lock(730194)')

        # Stub Supabase auth/storage schemas and roles for local/test execution against the hosted migration tree.
        c.execute(
            "CREATE SCHEMA IF NOT EXISTS auth;"
            "CREATE TABLE IF NOT EXISTS auth.users("
            "  id uuid PRIMARY KEY, email text, email_confirmed_at timestamptz,"
            "  is_anonymous boolean DEFAULT false, banned_until timestamptz, deleted_at timestamptz"
            ");"
            "CREATE TABLE IF NOT EXISTS auth.sessions(id uuid PRIMARY KEY, user_id uuid, not_after timestamptz);"
            "CREATE OR REPLACE FUNCTION auth.uid() RETURNS uuid LANGUAGE sql STABLE AS $$"
            "  SELECT (nullif(current_setting('request.jwt.claims', true), '')::jsonb->>'sub')::uuid"
            "$$;"
            "CREATE SCHEMA IF NOT EXISTS storage;"
            "CREATE TABLE IF NOT EXISTS storage.buckets("
            "  id text PRIMARY KEY, name text, public boolean, file_size_limit bigint, allowed_mime_types text[]"
            ");"
        )
        for role in ('anon', 'authenticated'):
            if not c.execute('SELECT 1 FROM pg_roles WHERE rolname=%s', (role,)).fetchone():
                c.execute(sql.SQL('CREATE ROLE {} NOLOGIN').format(sql.Identifier(role)))

        for role, raw_password in role_passwords.items():
            verifier = scram_sha256_verifier(raw_password)
            if not c.execute('SELECT 1 FROM pg_roles WHERE rolname=%s', (role,)).fetchone():
                c.execute(
                    sql.SQL('CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOBYPASSRLS NOINHERIT').format(
                        sql.Identifier(role), sql.Literal(verifier)
                    )
                )
            else:
                c.execute(
                    sql.SQL('ALTER ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOBYPASSRLS NOINHERIT').format(
                        sql.Identifier(role), sql.Literal(verifier)
                    )
                )

        has_shield = c.execute("SELECT 1 FROM information_schema.schemata WHERE schema_name='shield'").fetchone()
        applied = set()
        if has_shield and c.execute("SELECT to_regclass('shield.schema_migrations')").fetchone()[0]:
            applied = {r[0] for r in c.execute('SELECT version FROM shield.schema_migrations')}

        for migration in sorted((R / 'supabase/migrations').glob('*.sql')):
            if migration.name.endswith(SKIP_HOSTED_SCHEDULER):
                continue
            version = migration.name.split('_', 1)[0]
            if version in applied:
                continue
            body = migration.read_text(encoding='utf-8')
            body = body.replace('CREATE ROLE shield_app NOLOGIN NOSUPERUSER NOBYPASSRLS NOINHERIT;', '')
            body = body.replace('CREATE ROLE shield_worker NOLOGIN NOSUPERUSER NOBYPASSRLS NOINHERIT;', '')
            c.execute(body)
            c.execute('INSERT INTO shield.schema_migrations(version) VALUES(%s) ON CONFLICT DO NOTHING', (version,))

        # Local test/demo mode authenticates via shield.sessions and shield.login_attempts.
        c.execute('GRANT SELECT, INSERT, UPDATE ON shield.sessions, shield.login_attempts TO shield_app')
        c.execute('DROP POLICY IF EXISTS local_session_access ON shield.sessions')
        c.execute('CREATE POLICY local_session_access ON shield.sessions FOR ALL TO shield_app USING (true) WITH CHECK (true)')
        c.execute('DROP POLICY IF EXISTS local_login_attempt_access ON shield.login_attempts')
        c.execute('CREATE POLICY local_login_attempt_access ON shield.login_attempts FOR ALL TO shield_app USING (true) WITH CHECK (true)')

        if seed_demo:
            _seed_demo(c)

    if seed_demo:
        print('Single-source hosted migrations, least-privilege roles/RLS and ten isolated role/scope test accounts ready. Credentials: .runtime/demo-accounts.json')
    else:
        print('Single-source hosted migrations and least-privilege roles/RLS ready (demo accounts not seeded).')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seed-demo', action='store_true', help='Seed isolated synthetic demo accounts into .runtime/demo-accounts.json.')
    args = parser.parse_args(argv)
    setup(
        os.environ['ADMIN_DATABASE_URL'],
        os.environ['APP_DB_PASSWORD'],
        os.environ['WORKER_DB_PASSWORD'],
        seed_demo=args.seed_demo,
    )


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        raise SystemExit(str(exc)) from None
