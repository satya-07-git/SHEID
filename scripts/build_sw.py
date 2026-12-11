"""Cache the built shell and every hashed local asset; never cache API/session responses."""
import json
from pathlib import Path
import hashlib
R=Path(__file__).resolve().parents[1]/'frontend/dist'
assets=['/','/index.html','/help','/privacy','/login','/icon.svg','/manifest.webmanifest']+['/assets/'+p.name for p in (R/'assets').iterdir() if p.is_file()]
version='shield-shell-'+hashlib.sha256(b''.join(p.read_bytes() for p in sorted(R.rglob('*')) if p.is_file() and p.name!='sw.js')).hexdigest()[:12]
(R/'sw.js').write_text('const CACHE='+json.dumps(version)+'; const ASSETS='+json.dumps(assets)+''';
self.addEventListener('install',event=>event.waitUntil(caches.open(CACHE).then(cache=>cache.addAll(ASSETS))));
self.addEventListener('activate',event=>event.waitUntil(caches.keys().then(keys=>Promise.all(keys.filter(k=>k.startsWith('shield-shell-')&&k!==CACHE).map(k=>caches.delete(k))))));
self.addEventListener('message',event=>{
 if(event.data?.type==='SKIP_WAITING'){self.skipWaiting();return;}
 if(event.data?.type==='CHECK_OFFLINE_SHELL'&&event.ports[0]){
  event.waitUntil(caches.open(CACHE).then(cache=>Promise.all(ASSETS.map(asset=>cache.match(asset)))).then(hits=>event.ports[0].postMessage({ready:hits.every(Boolean)})).catch(()=>event.ports[0].postMessage({ready:false})));
 }
});
self.addEventListener('fetch',event=>{
 const req=event.request,url=new URL(req.url);
 if(url.origin!==self.location.origin||req.method!=='GET'||url.pathname.startsWith('/api/'))return;
 if(req.mode==='navigate'){event.respondWith(fetch(req).catch(()=>caches.match('/index.html')));return;}
 if(url.pathname.startsWith('/assets/')||['/icon.svg','/manifest.webmanifest'].includes(url.pathname))event.respondWith(caches.match(req).then(hit=>hit||fetch(req)));
});
''')
print('Built versioned offline shell:',version)
