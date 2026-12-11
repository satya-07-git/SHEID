"""Generate PostgreSQL SCRAM-SHA-256 password verifiers without sending cleartext in SQL."""
import base64
import hashlib
import hmac
import secrets


def scram_sha256_verifier(password: str, iterations: int = 4096, salt: bytes | None = None) -> str:
    """Return a PostgreSQL-compatible SCRAM-SHA-256 verifier string for CREATE/ALTER ROLE."""
    if not isinstance(password, str) or not password:
        raise ValueError('A non-empty password is required.')
    if '\x00' in password:
        raise ValueError('Password must not contain NUL bytes.')
    if iterations < 4096:
        raise ValueError('SCRAM-SHA-256 requires at least 4096 iterations.')
    salt_bytes = secrets.token_bytes(16) if salt is None else salt
    if not salt_bytes:
        raise ValueError('SCRAM salt must not be empty.')
    salted_password = hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), salt_bytes, iterations, dklen=32)
    client_key = hmac.new(salted_password, b'Client Key', hashlib.sha256).digest()
    stored_key = hashlib.sha256(client_key).digest()
    server_key = hmac.new(salted_password, b'Server Key', hashlib.sha256).digest()
    return (
        f'SCRAM-SHA-256${iterations}:{base64.b64encode(salt_bytes).decode("ascii")}'
        f'${base64.b64encode(stored_key).decode("ascii")}:{base64.b64encode(server_key).decode("ascii")}'
    )
