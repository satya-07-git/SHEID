"""Vercel entrypoint. No credentials are stored in the deployment source."""
import os
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

root=Path(__file__).resolve().parents[1]
os.environ['SHIELD_DEPLOYMENT_ENV']='production'
os.environ['MEDIA_ROOT']='/tmp/shield-media'
parts=urlsplit(os.environ['DATABASE_URL'])
query=dict(parse_qsl(parts.query))
query.update(sslmode='verify-full',sslrootcert=str(root/'supabase/prod-ca-2021.crt'))
os.environ['DATABASE_URL']=urlunsplit(parts._replace(query=urlencode(query)))
from backend.app.main import app
from backend.app.routing import vercel_query_string

@app.middleware('http')
async def normalize_vercel_rewrite(request, call_next):
    request.scope['query_string']=vercel_query_string(request.scope['path'],request.scope.get('query_string',b''))
    return await call_next(request)
