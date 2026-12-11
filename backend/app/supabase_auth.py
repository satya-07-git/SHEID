"""Supabase verifies identity; SHIELD's database remains the authority for permissions."""
import atexit
import base64
import hashlib
import hmac
import json
import os
import re
import time
import uuid
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException

AUTH_MODE = os.environ.get('AUTH_MODE', 'local')
SUPABASE_URL = os.environ.get('SUPABASE_URL', '').rstrip('/')
PUBLISHABLE_KEY = os.environ.get('SUPABASE_PUBLISHABLE_KEY', '')
GOOGLE_ENABLED = os.environ.get('SUPABASE_GOOGLE_ENABLED', 'false').lower() == 'true'
EMAIL_ENABLED = os.environ.get('SUPABASE_EMAIL_ENABLED', 'true').lower() == 'true'
# Enable only after a code template and real sender delivery have been verified.
EMAIL_OTP_ENABLED = os.environ.get('SUPABASE_EMAIL_OTP_ENABLED', 'false').lower() == 'true'
HTTP_CLIENT=httpx.Client(timeout=10,follow_redirects=False,limits=httpx.Limits(max_connections=20,max_keepalive_connections=10))
atexit.register(HTTP_CLIENT.close)

def validate_configuration():
    if AUTH_MODE not in {'local', 'supabase'}:
        raise RuntimeError('AUTH_MODE must be local or supabase.')
    if os.environ.get('SHIELD_DEPLOYMENT_ENV')=='production' and AUTH_MODE!='supabase':
        raise RuntimeError('Production requires managed Supabase authentication.')
    if AUTH_MODE != 'supabase':
        return
    parsed = urlsplit(SUPABASE_URL)
    local = parsed.hostname in {'localhost', '127.0.0.1'} and os.environ.get('SHIELD_LOCAL_DEMO') == '1'
    if not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path or (parsed.scheme != 'https' and not (parsed.scheme == 'http' and local)):
        raise RuntimeError('SUPABASE_URL must be an HTTPS project origin.')
    if not PUBLISHABLE_KEY.startswith('sb_publishable_'):
        raise RuntimeError('Use a Supabase publishable key; secret/service-role keys must never reach clients.')
    if os.environ.get('SHIELD_DEPLOYMENT_ENV')=='production':
        origin=os.environ.get('SHIELD_PUBLIC_ORIGIN','')
        public=urlsplit(origin)
        if public.scheme!='https' or not public.hostname or public.hostname in {'localhost','127.0.0.1','::1'} or public.username or public.password or public.query or public.fragment or public.path:
            raise RuntimeError('Production requires an exact public HTTPS origin.')
        if os.environ.get('SHIELD_LOCAL_DEMO')=='1' or os.environ.get('MEDIA_BACKEND')!='supabase':
            raise RuntimeError('Production requires secure cookies and private hosted Storage.')
        if os.environ.get('ALLOWED_ORIGINS')!=origin:
            raise RuntimeError('Production mutations must use the exact published origin.')

validate_configuration()

def public_config():
    if AUTH_MODE != 'supabase':
        return {'mode': 'local'}
    return {'mode': 'supabase', 'url': SUPABASE_URL, 'publishable_key': PUBLISHABLE_KEY,
            'google_enabled': GOOGLE_ENABLED, 'email_enabled': EMAIL_ENABLED,
            'email_otp_enabled': EMAIL_OTP_ENABLED}

JWT_RE=re.compile(r'^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$')

def verified_identity(token):
    """Never authorize from an unverified JWT or user-editable metadata."""
    if not token or len(token) > 16384 or not JWT_RE.fullmatch(token):
        raise HTTPException(401, 'Sign in to send. Your local records are preserved.')
    try:
        response = HTTP_CLIENT.get(SUPABASE_URL + '/auth/v1/user',
                             headers={'apikey': PUBLISHABLE_KEY, 'Authorization': 'Bearer ' + token},
                             timeout=10, follow_redirects=False)
    except httpx.RequestError:
        raise HTTPException(503, 'Identity service is unavailable. Saved work is retained.') from None
    if response.status_code in (401, 403):
        raise HTTPException(401, 'Sign in again. Your local records are preserved.')
    if response.status_code != 200:
        raise HTTPException(503, 'Identity service could not verify this session. Retry while connected.')
    try:
        user = response.json()
        user_id = uuid.UUID(user['id'])
        if user.get('is_anonymous') or not user.get('email_confirmed_at'):
            raise ValueError('A verified invited identity is required.')
        # Decoding is safe only AFTER the Auth server has verified this exact token.
        payload = token.split('.')[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + '=' * (-len(payload) % 4)))
        session_id = uuid.UUID(claims['session_id'])
        if uuid.UUID(claims['sub']) != user_id or claims['iss'] != SUPABASE_URL + '/auth/v1' or claims['aud'] != 'authenticated':
            raise ValueError('Unexpected token issuer, subject or audience.')
        expires = int(claims['exp'])
        if expires <= time.time():
            raise ValueError('Expired access token.')
    except (KeyError, ValueError, TypeError, IndexError):
        raise HTTPException(401, 'A verified, active Supabase session is required.') from None
    return {'user_id': user_id, 'session_id': session_id, 'expires': expires, 'email':user.get('email','').strip().lower(),'aal':claims.get('aal','aal1'),'mfa_enrolled':any(f.get('status')=='verified' for f in (user.get('factors') or []))}

def csrf_for(session_id, key):
    return hmac.new(key, ('supabase-csrf:' + str(session_id)).encode(), hashlib.sha256).hexdigest()

def revoke_session(token):
    try:
        response = HTTP_CLIENT.post(SUPABASE_URL + '/auth/v1/logout?scope=local',
                              headers={'apikey': PUBLISHABLE_KEY, 'Authorization': 'Bearer ' + token},
                              timeout=10, follow_redirects=False)
    except httpx.RequestError:
        raise HTTPException(503, 'Could not sign out of the identity service. Reconnect and retry.') from None
    if response.status_code not in (200, 204):
        raise HTTPException(503, 'Could not finish provider sign-out. Reconnect and retry.')
