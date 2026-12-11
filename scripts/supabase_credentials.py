"""Owner-only, hidden terminal entry for the selected SHIELD project's secrets.

Run from the repository: .venv/bin/python -m scripts.supabase_credentials
Verifies access, saves an ignored mode-0600 file, and never switches services.
"""
import getpass
import os
import re
import sys
import warnings
from pathlib import Path
from urllib.parse import quote

import httpx
import psycopg

from scripts.supabase_runtime import write_env,container_cert_path

ROOT = Path(__file__).resolve().parents[1]
PROJECT = 'kvfqyzvwvunmtptvsatb'
ORIGIN = 'https://' + PROJECT + '.supabase.co'
# Exact session-pooler endpoint observed in this project's Connect dialog.
def pooler_query():
    cert=Path(os.environ.get('SUPABASE_DB_SSLROOTCERT') or str(ROOT/'supabase/prod-ca-2021.crt'))
    if not cert.is_file():
        raise ValueError('Supabase database CA certificate is required for sslmode=verify-full (expected at supabase/prod-ca-2021.crt or SUPABASE_DB_SSLROOTCERT).')
    return f'sslmode=verify-full&sslrootcert={quote(str(cert.resolve()),safe="")}'
POOLER='aws-0-ap-south-1.pooler.supabase.com:5432/postgres'


def expected_table_counts() -> set[int]:
    counts = {19, 20, 25, 29, 30}
    migrations_dir = ROOT / 'supabase/migrations'
    if migrations_dir.is_dir():
        total = 0
        for migration in sorted(migrations_dir.glob('*.sql')):
            total += len(
                re.findall(
                    r'\bCREATE\s+TABLE\b',
                    migration.read_text(encoding='utf-8'),
                    flags=re.IGNORECASE,
                )
            )
            if total:
                counts.add(total)
    return counts


def capture():
    target = ROOT / '.runtime/supabase-admin.env'
    if not sys.stdin.isatty():
        raise ValueError('Use an interactive terminal so secret input stays hidden.')
    if target.exists():
        raise ValueError('Private configuration already exists; it will not be overwritten.')
    print('SHIELD Supabase setup. Input below is hidden; nothing is sent to chat.')
    with warnings.catch_warnings():
        warnings.simplefilter('error',getpass.GetPassWarning)
        try:
            password = getpass.getpass('Supabase project DATABASE PASSWORD: ')
            secret = getpass.getpass('Supabase SECRET API KEY (sb_secret_...): ')
        except getpass.GetPassWarning:
            raise ValueError('Terminal cannot hide input. No credentials were saved.') from None
    if not password or not secret.startswith('sb_secret_') or any(c in secret for c in '\r\n'):
        raise ValueError('A database password and a modern server secret key are required.')
    query = pooler_query()
    container_cert_path(str(Path(os.environ.get('SUPABASE_DB_SSLROOTCERT') or str(ROOT/'supabase/prod-ca-2021.crt')).resolve()))
    admin = 'postgresql://postgres.' + PROJECT + ':' + quote(password, safe='') + '@' + POOLER + '?' + query
    try:
        with psycopg.connect(admin, connect_timeout=10) as connection:
            count = connection.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema='shield'").fetchone()[0]
            if count not in expected_table_counts():
                raise ValueError('The selected database does not have the expected SHIELD schema.')
        with httpx.Client(timeout=10, follow_redirects=False) as client:
            response = client.get(ORIGIN + '/storage/v1/bucket/shield-evidence', headers={'apikey': secret})
            if response.status_code != 200 or response.json().get('public') is not False:
                raise ValueError('The secret key could not verify the private SHIELD bucket.')
    except Exception:
        raise ValueError('Access verification failed. Check the SHIELD database password, secret key and network; no credentials were saved.') from None
    # The browser publishable key is public configuration already supplied by the owner.
    values = {
        'SUPABASE_PROJECT_REF': PROJECT,
        'SUPABASE_URL': ORIGIN,
        'SUPABASE_PUBLISHABLE_KEY': 'sb_publishable_cF_HJQ3gdE4PH-8BYCnKKw_MUJdIqfF',
        'SUPABASE_ADMIN_DATABASE_URL': admin,
        'SUPABASE_RUNTIME_DATABASE_URL': 'postgresql://' + POOLER + '?' + query,
        'SUPABASE_SECRET_KEY': secret,
    }
    write_env(target, values)
    print('Credentials verified and saved privately. Tell Codex to continue. No services were switched.')


if __name__ == '__main__':
    try:
        capture()
    except (ValueError, OSError) as error:
        raise SystemExit(str(error)) from None
    except (KeyboardInterrupt, EOFError):
        raise SystemExit('Cancelled. No services were switched.') from None
    