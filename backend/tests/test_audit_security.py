"""Security audit regressions: setup guards, SCRAM verifiers, distinct DB passwords, proxy rate-limiting, and npm env isolation."""
import base64
import importlib
import os
import re
import sys
from pathlib import Path
from types import SimpleNamespace
import pytest
from starlette.requests import Request

ROOT = Path(__file__).resolve().parents[2]


def _main_module():
    os.environ.setdefault('DATABASE_URL', 'postgresql://u:p@127.0.0.1:59999/db')
    os.environ.setdefault('MEDIA_SIGNING_KEY', 'fixture-signing-key')
    from backend.app import main
    return main


def _make_request(client_host='203.0.113.50', xff=None):
    headers = [(b'origin', b'http://testserver')]
    if xff is not None:
        headers.append((b'x-forwarded-for', xff.encode('latin-1')))
    scope = {
        'type': 'http',
        'method': 'POST',
        'path': '/api/v1/session/login',
        'headers': headers,
    }
    if client_host is not None:
        scope['client'] = (client_host, 12345)
    return Request(scope)


def test_scram_sha256_verifier_matches_rfc7677_vector_and_uses_random_salt():
    from scripts.pg_scram import scram_sha256_verifier

    verifier = scram_sha256_verifier('pencil', iterations=4096, salt=base64.b64decode('QSXCR+Q6sek8bf92'))
    assert verifier == (
        'SCRAM-SHA-256$4096:QSXCR+Q6sek8bf92'
        '$FO+9jBb3MUukt6jJnzjPZOWc5ow/Pu6JtPyju0aqaE8=:qxJ1SbmSAi5EcS0J5Ck/cKAm/+Ixa+Kwp63f4OHDgzo='
    )
    a = scram_sha256_verifier('same-secret')
    b = scram_sha256_verifier('same-secret')
    assert a != b
    assert a.startswith('SCRAM-SHA-256$4096:')
    with pytest.raises(ValueError):
        scram_sha256_verifier('')
    with pytest.raises(ValueError):
        scram_sha256_verifier('secret', iterations=100)


def test_setup_refuses_non_loopback_hosts_libpq_overrides_and_supabase_mode():
    from scripts import setup

    for bad_dsn in [
        'postgresql://postgres:pw@db.project.supabase.co:5432/postgres?sslmode=verify-full',
        'postgresql://postgres:pw@aws-0-ap-south-1.pooler.supabase.com:5432/postgres',
        'postgresql://postgres:pw@postgres:5432/shield',
        'postgresql://postgres:pw@127.0.0.1,evil.example:5432/shield',
        'postgresql://postgres:pw@127.0.0.1:5432/shield?host=evil.example',
        'postgresql://postgres:pw@127.0.0.1:5432/shield?hostaddr=198.51.100.1',
    ]:
        with pytest.raises(ValueError):
            setup.validate_local_target(bad_dsn, auth_mode='local')

    for ok_dsn in [
        'postgresql://shield_owner:pw@127.0.0.1:55439/shield',
        'postgresql://shield_owner:pw@localhost:5432/shield',
        'postgresql://shield_owner:pw@[::1]:5432/shield',
    ]:
        setup.validate_local_target(ok_dsn, auth_mode='local')

    with pytest.raises(ValueError, match='AUTH_MODE=supabase'):
        setup.validate_local_target('postgresql://shield_owner:pw@127.0.0.1:5432/shield', auth_mode='supabase')


def test_setup_requires_distinct_passwords_uses_scram_and_gates_demo_seeding(tmp_path, monkeypatch):
    from scripts import setup

    monkeypatch.setattr(setup, 'R', tmp_path)
    mig_dir = tmp_path / 'supabase/migrations'
    mig_dir.mkdir(parents=True)
    (mig_dir / '001_init.sql').write_text('CREATE SCHEMA IF NOT EXISTS shield;', encoding='utf-8')

    executed = []

    class FakeCursor:
        def __init__(self, res):
            self.res = res

        def fetchone(self):
            return self.res

        def __iter__(self):
            return iter(self.res)

    class FakeConn:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def execute(self, query, args=()):
            s = query.as_string(None) if hasattr(query, 'as_string') else str(query)
            executed.append((s, args))
            if 'pg_roles' in s:
                return FakeCursor(None)
            if 'information_schema.schemata' in s:
                return FakeCursor(None)
            return FakeCursor(None)

    monkeypatch.setattr(setup.psycopg, 'connect', lambda dsn: FakeConn())

    with pytest.raises(ValueError, match='distinct'):
        setup.setup('postgresql://shield_owner:pw@127.0.0.1:5432/shield', 'same-pw', 'same-pw', auth_mode='local')

    app_pw = 'app-cleartext-secret-xyz'
    worker_pw = 'worker-cleartext-secret-abc'
    setup.setup('postgresql://shield_owner:pw@127.0.0.1:5432/shield', app_pw, worker_pw, seed_demo=False, auth_mode='local')

    sql_text = '\n'.join(q for q, _ in executed)
    assert app_pw not in sql_text
    assert worker_pw not in sql_text
    assert sql_text.count('SCRAM-SHA-256$4096:') == 2
    assert 'shield.users' not in sql_text
    assert not (tmp_path / '.runtime/demo-accounts.json').exists()

    executed.clear()
    setup.setup('postgresql://shield_owner:pw@127.0.0.1:5432/shield', app_pw, worker_pw, seed_demo=True, auth_mode='local')
    seeded_sql = '\n'.join(q for q, _ in executed)
    assert 'INSERT INTO shield.users' in seeded_sql
    assert (tmp_path / '.runtime/demo-accounts.json').is_file()


def test_init_env_generates_distinct_app_and_worker_passwords(tmp_path, monkeypatch):
    runtime = tmp_path / '.runtime'
    runtime.mkdir()
    monkeypatch.setattr(Path, 'resolve', lambda self: tmp_path / 'scripts/init_env.py' if 'init_env' in str(self) else self)
    # Run init_env logic against tmp_path by loading with patched __file__
    ns = {'__file__': str(tmp_path / 'scripts/init_env.py')}
    (tmp_path / 'scripts').mkdir()
    code = (ROOT / 'scripts/init_env.py').read_text(encoding='utf-8')
    exec(compile(code, str(ROOT / 'scripts/init_env.py'), 'exec'), ns)

    env_text = (runtime / 'env').read_text(encoding='utf-8')
    parsed = dict(line.split('=', 1) for line in env_text.strip().splitlines())
    assert parsed['APP_DB_PASSWORD'] != parsed['WORKER_DB_PASSWORD']
    assert parsed['SHIELD_DB_PASSWORD'] != parsed['APP_DB_PASSWORD']
    assert parsed['SHIELD_DB_PASSWORD'] != parsed['WORKER_DB_PASSWORD']
    assert f"shield_app:{parsed['APP_DB_PASSWORD']}@" in parsed['DATABASE_URL']
    assert f"shield_worker:{parsed['WORKER_DB_PASSWORD']}@" in parsed['WORKER_DATABASE_URL']


def test_supabase_runtime_sends_scram_verifier_instead_of_cleartext(tmp_path, monkeypatch):
    import shutil

    if importlib.util.find_spec('fcntl') is None:
        monkeypatch.setitem(sys.modules, 'fcntl', SimpleNamespace(LOCK_EX=2, LOCK_UN=8, flock=lambda *a: None))
    from scripts import supabase_runtime

    if os.name == 'nt':
        def _win_link(src, dst):
            if Path(dst).exists():
                raise FileExistsError(dst)
            shutil.copyfile(src, dst)

        monkeypatch.setattr(supabase_runtime.os, 'link', _win_link)

    proj = 'abc123def456'
    monkeypatch.setattr(supabase_runtime, 'R', tmp_path)
    monkeypatch.setenv('SUPABASE_PROJECT_REF', proj)
    monkeypatch.setenv('SUPABASE_URL', f'https://{proj}.supabase.co')
    monkeypatch.setenv('SUPABASE_PUBLISHABLE_KEY', 'sb_publishable_test')
    monkeypatch.setenv('SUPABASE_SECRET_KEY', 'sb_secret_test')
    monkeypatch.setenv('SUPABASE_ADMIN_DATABASE_URL', f'postgresql://postgres.{proj}:pw@aws-0-ap-south-1.pooler.supabase.com:5432/postgres?sslmode=verify-full')
    monkeypatch.setenv('SUPABASE_RUNTIME_DATABASE_URL', 'postgresql://aws-0-ap-south-1.pooler.supabase.com:5432/postgres?sslmode=verify-full')

    alter_statements = []

    class DummyConn:
        def __init__(self, dsn):
            self.dsn = dsn

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def execute(self, q, args=()):
            class Res:
                def __init__(self, v):
                    self.v = v

                def fetchone(self):
                    return self.v

            s = q.as_string(None) if hasattr(q, 'as_string') else str(q)
            if 'ALTER ROLE' in s:
                alter_statements.append(s)
            if 'pg_roles' in s:
                return Res((False, False, False, False, False))
            if 'current_user' in s:
                user = 'shield_app' if f'shield_app.{proj}' in self.dsn else 'shield_worker'
                return Res((user,))
            return Res((0,))

    monkeypatch.setattr(supabase_runtime.psycopg, 'connect', lambda dsn: DummyConn(dsn))
    supabase_runtime.configure()

    login_alters = [s for s in alter_statements if 'LOGIN PASSWORD' in s]
    assert len(login_alters) == 2
    api_env = (tmp_path / '.runtime/supabase-api.env').read_text(encoding='utf-8')
    worker_env = (tmp_path / '.runtime/supabase-worker.env').read_text(encoding='utf-8')
    for stmt in login_alters:
        assert 'SCRAM-SHA-256$4096:' in stmt
    # Cleartext passwords in the env files must not appear in any ALTER ROLE SQL.
    for env_line in (api_env + worker_env).splitlines():
        if env_line.startswith('DATABASE_URL='):
            assert env_line.split(':', 2)[2].split('@', 1)[0] not in '\n'.join(login_alters)


def test_login_rate_limit_client_host_respects_trusted_proxies(monkeypatch):
    main = _main_module()

    # Without trusted proxies configured, X-Forwarded-For is ignored.
    monkeypatch.delenv('SHIELD_TRUSTED_PROXIES', raising=False)
    assert main.login_client_host(_make_request('198.51.100.7', '1.2.3.4')) == '198.51.100.7'
    assert main.login_client_host(_make_request(None, '1.2.3.4')) == 'unknown'

    # With a trusted proxy CIDR configured, untrusted callers still cannot spoof XFF.
    monkeypatch.setenv('SHIELD_TRUSTED_PROXIES', '127.0.0.1, 10.0.0.0/8')
    assert main.login_client_host(_make_request('198.51.100.7', '1.2.3.4')) == '198.51.100.7'

    # Trusted proxy callers extract the rightmost untrusted IP from X-Forwarded-For.
    assert main.login_client_host(_make_request('10.1.2.3', '1.2.3.4, 203.0.113.9')) == '203.0.113.9'
    assert main.login_client_host(_make_request('127.0.0.1', '203.0.113.9, 10.0.0.5')) == '203.0.113.9'

    # Malformed X-Forwarded-For falls back safely to the socket peer host.
    assert main.login_client_host(_make_request('127.0.0.1', 'not-an-ip')) == '127.0.0.1'
    assert main.login_client_host(_make_request('127.0.0.1', None)) == '127.0.0.1'


def test_run_local_and_compose_isolate_npm_and_separate_worker_credentials():
    run_local = (ROOT / 'scripts/run-local.sh').read_text(encoding='utf-8')
    assert run_local.index('npm --prefix frontend ci') < run_local.index('source .runtime/env')
    assert run_local.index('npm --prefix frontend run build') < run_local.index('source .runtime/env')
    assert re.search(r'(?m)^\s*set\s+-a\b', run_local) is None
    assert 'scripts/setup.py --seed-demo' in run_local

    compose = (ROOT / 'infra/compose.yaml').read_text(encoding='utf-8')
    assert re.search(r'command:\s*\[python,\s*scripts/setup\.py,\s*--seed-demo\]', compose)
    assert 'WORKER_DB_PASSWORD: ${WORKER_DB_PASSWORD:?Set WORKER_DB_PASSWORD}' in compose
    assert 'shield_worker:${WORKER_DB_PASSWORD:?Set WORKER_DB_PASSWORD}@postgres:5432/shield' in compose
    assert 'shield_worker:${APP_DB_PASSWORD}' not in compose
