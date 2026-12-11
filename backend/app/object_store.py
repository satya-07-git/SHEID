"""Private objects behind the API's existing actor/site/task checks.

Supabase keys stay server-side. Supabase Storage URLs are never returned as bearer links.
"""
import atexit,os
from functools import wraps
from pathlib import Path
from urllib.parse import quote, urlsplit
import httpx

MAX_OBJECT_BYTES = 5 * 1024 * 1024

class LocalObjects:
    def __init__(self, root):
        self.root=Path(root);self.root.mkdir(parents=True,exist_ok=True)
    def path(self,key):
        if not key or Path(key).name!=key or key in {'.','..'} or '\\' in key:
            raise ValueError('Invalid object key.')
        return self.root/key
    def read(self,key):
        path=self.path(key)
        if path.stat().st_size>MAX_OBJECT_BYTES:raise ValueError('Stored object exceeds the media limit.')
        return path.read_bytes()
    def write(self,key,data,mime):
        if len(data)>MAX_OBJECT_BYTES:raise ValueError('Stored object exceeds the media limit.')
        self.path(key).write_bytes(data)
    def exists(self,key):return self.path(key).is_file()
    def delete(self,key):self.path(key).unlink(missing_ok=True)

def storage_io(method):
    @wraps(method)
    def checked(*args,**kwargs):
        try:return method(*args,**kwargs)
        except (httpx.RequestError,httpx.StreamError):raise OSError('Private storage connection failed.') from None
    return checked

class SupabaseObjects:
    def __init__(self,url,secret,bucket='shield-evidence',client=None):
        parsed=urlsplit(url)
        if parsed.scheme!='https' or not parsed.hostname or parsed.path or parsed.query or parsed.fragment or parsed.username:
            raise ValueError('Storage requires an HTTPS project origin.')
        if not secret.startswith('sb_secret_'):raise ValueError('Storage requires a server-only Supabase secret key.')
        if not bucket or any(c not in 'abcdefghijklmnopqrstuvwxyz0123456789-' for c in bucket):raise ValueError('Invalid private bucket name.')
        self.url=url.rstrip('/')+'/storage/v1/object';self.bucket=bucket
        self.client=client or httpx.Client(timeout=30,follow_redirects=False)
        if client is None:atexit.register(self.client.close)
        self.headers={'apikey':secret}
    def object_url(self,key,authenticated=False):
        if not key or Path(key).name!=key or key in {'.','..'} or '\\' in key:raise ValueError('Invalid object key.')
        return self.url+('/authenticated' if authenticated else '')+'/'+quote(self.bucket,safe='')+'/'+quote(key,safe='')
    @storage_io
    def read(self,key):
        # Bounded streaming prevents a misconfigured bucket from exhausting worker memory.
        with self.client.stream('GET',self.object_url(key,True),headers=self.headers) as response:
            if response.status_code!=200:raise OSError('Private object download failed.')
            data=bytearray()
            for chunk in response.iter_bytes():
                data.extend(chunk)
                if len(data)>MAX_OBJECT_BYTES:raise ValueError('Stored object exceeds the media limit.')
            return bytes(data)
    @storage_io
    def write(self,key,data,mime):
        if len(data)>MAX_OBJECT_BYTES:raise ValueError('Stored object exceeds the media limit.')
        response=self.client.post(self.object_url(key),headers={**self.headers,'Content-Type':mime,'x-upsert':'false'},content=data)
        if response.status_code not in (200,201):raise OSError('Private object upload failed.')
    @storage_io
    def exists(self,key):
        path=self.object_url(key).removeprefix(self.url)
        response=self.client.get(self.url+'/info'+path,headers=self.headers)
        if response.status_code==200:return True
        try:code=response.json().get('code')
        except (ValueError,AttributeError):code=None
        if code=='NoSuchKey' or (response.status_code==404 and code is None):return False
        raise OSError('Private object availability could not be checked.')
    @storage_io
    def delete(self,key):
        # Keys are attempt-specific. Never delete the whole bucket or overwrite selected proof.
        self.object_url(key)
        response=self.client.request('DELETE',self.url+'/'+quote(self.bucket,safe=''),headers=self.headers,json={'prefixes':[key]})
        if response.status_code not in (200,204,404):raise OSError('Private orphan cleanup failed.')

def configured_store(root):
    backend=os.environ.get('MEDIA_BACKEND','local')
    if backend=='local':return LocalObjects(root)
    if backend=='supabase':return SupabaseObjects(os.environ['SUPABASE_URL'],os.environ['SUPABASE_SECRET_KEY'],os.environ.get('SUPABASE_STORAGE_BUCKET','shield-evidence'))
    raise RuntimeError('MEDIA_BACKEND must be local or supabase.')
