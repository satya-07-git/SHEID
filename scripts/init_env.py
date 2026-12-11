"""Generate private local-only configuration; never put live credentials in source or stdout."""
import secrets
from pathlib import Path

p = Path(__file__).resolve().parents[1] / '.runtime/env'
p.parent.mkdir(exist_ok=True, mode=0o700)
if not p.exists():
    owner = secrets.token_hex(24)
    app = secrets.token_hex(24)
    worker = secrets.token_hex(24)
    p.write_text(
        f'SHIELD_DB_PASSWORD={owner}\n'
        f'APP_DB_PASSWORD={app}\n'
        f'WORKER_DB_PASSWORD={worker}\n'
        f'ADMIN_DATABASE_URL=postgresql://shield_owner:{owner}@127.0.0.1:55439/shield\n'
        f'DATABASE_URL=postgresql://shield_app:{app}@127.0.0.1:55439/shield\n'
        f'WORKER_DATABASE_URL=postgresql://shield_worker:{worker}@127.0.0.1:55439/shield\n'
        f'MEDIA_SIGNING_KEY={secrets.token_hex(32)}\n'
        f'SHIELD_LOCAL_DEMO=1\n',
        encoding='utf-8',
    )
    p.chmod(0o600)
print('Local configuration ready in .runtime/env (not printed).')
