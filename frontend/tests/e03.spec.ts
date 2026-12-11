import {test,expect,type Page} from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
const root=path.resolve(import.meta.dirname,'../..');
const creds=JSON.parse(fs.readFileSync(path.join(root,'.runtime/demo-accounts.json'),'utf8'));
async function login(page:Page){await page.goto('/login');await page.getByLabel('Identifier',{exact:true}).fill('reporter@shield.demo');await page.getByLabel('Password',{exact:true}).fill(creds.password);await page.getByRole('button',{name:'Sign in',exact:true}).click();await expect(page).toHaveURL('/app/report');await expect(page.locator('.field-checklist').getByText('Prepared',{exact:true})).toBeVisible()}
async function store(page:Page,table:string){return page.evaluate(async(table)=>{const db=await new Promise<IDBDatabase>((resolve,reject)=>{const r=indexedDB.open('shield-field-v1');r.onsuccess=()=>resolve(r.result);r.onerror=()=>reject(r.error)});return new Promise<any[]>((resolve,reject)=>{const tx=db.transaction(table);const r=tx.objectStore(table).getAll();r.onsuccess=()=>{db.close();resolve(r.result)};r.onerror=()=>reject(r.error)})},table)}
async function capture(page:Page){await page.getByRole('button',{name:'No photo / unsafe to capture'}).click();await page.getByLabel(/Landmark/).fill('SYNTHETIC E03 '+Date.now());await page.getByLabel(/What did you observe/).fill('Original immutable source note');await page.getByRole('button',{name:'Save report on this device'}).click();await expect(page).toHaveURL(/\/app\/reports\//);return page.url()}
const problem=(status:number)=>({status,contentType:'application/problem+json',body:JSON.stringify({detail:status===401?'Sign in to send. Your local records are preserved.':status===403?'This action is outside your allowed site or role.':'A newer version exists. Reconcile your saved intent.'})});
async function foreground(page:Page){await page.evaluate(()=>dispatchEvent(new Event('online')))}

test('E03: reconnect recovers a dropped committed response using the frozen payload and stable receipt URL',async({page,context})=>{
 await login(page);await context.setOffline(true);const url=await capture(page);const op=(await store(page,'outbox'))[0];expect(op.payload.description).toBe('Original immutable source note');
 // Simulate a stale draft writer: delivery must use the saved command rather than rebuild source input.
 await page.evaluate(async()=>{const db=await new Promise<IDBDatabase>(resolve=>{const r=indexedDB.open('shield-field-v1');r.onsuccess=()=>resolve(r.result)});await new Promise<void>(resolve=>{const tx=db.transaction('drafts','readwrite'),s=tx.objectStore('drafts'),r=s.get(location.pathname.split('/').pop()!);r.onsuccess=()=>s.put({...r.result,description:'Stale local edit after queueing'});tx.oncomplete=()=>{db.close();resolve()}})});
 let committed:any,sent:any,key='';await context.route('**/api/v1/reports',async route=>{if(route.request().method()!=='POST')return route.continue();sent=route.request().postDataJSON();key=route.request().headers()['idempotency-key'];const response=await route.fetch();expect(response.status()).toBe(201);committed=(await response.json()).data;await route.abort()});
 await context.setOffline(false);await expect.poll(()=>!!committed).toBeTruthy();await expect(page.getByRole('heading',{name:'Report received',exact:true})).toBeVisible();expect(page.url()).toBe(url);expect(sent).toEqual(op.payload);expect(key).toBe(op.id);
 await context.unroute('**/api/v1/reports');
 const session=(await (await context.request.get('/api/v1/session')).json()).data;
 for(let n=0;n<3;n++){const replay=await context.request.post('/api/v1/reports',{data:sent,headers:{Origin:process.env.SHIELD_TEST_URL||'http://127.0.0.1:4180','X-CSRF-Token':session.csrf_token,'Idempotency-Key':key}});expect((await replay.json()).data).toEqual(committed)}
 const lookup=await context.request.get('/api/v1/reports?client_report_id='+op.aggregate);const rows=(await lookup.json()).data;expect(rows).toHaveLength(1);expect(rows[0].description).toBe('Original immutable source note');await page.getByRole('button',{name:'Sync now',exact:true}).click();await expect.poll(async()=>(await store(page,'outbox')).length).toBe(0);
});

for(const stage of ['session','report'])test('E03: 401 during '+stage+' pauses automatic sync across reload until original-author sign-in',async({page,context})=>{
 await login(page);await context.setOffline(true);const url=await capture(page);let rejected=0;
 const pattern=stage==='session'?'**/api/v1/session':'**/api/v1/reports';await context.route(pattern,async route=>{if(stage==='report'&&route.request().method()!=='POST')return route.continue();rejected++;await route.fulfill(problem(401))});
 await context.setOffline(false);await expect.poll(async()=>(await store(page,'outbox'))[0]?.state).toBe('auth_required');const count=rejected;await foreground(page);await foreground(page);await page.waitForTimeout(250);expect(rejected).toBe(count);
 await page.reload();await expect(page.getByRole('heading',{name:'Saved on this device',exact:true})).toBeVisible();const afterReload=rejected;await foreground(page);await page.waitForTimeout(250);expect(rejected).toBe(afterReload);expect(page.url()).toBe(url);
 await context.unroute(pattern);
 const session=(await (await context.request.get('/api/v1/session')).json()).data;await context.request.post('/api/v1/session/logout',{data:{},headers:{Origin:process.env.SHIELD_TEST_URL||'http://127.0.0.1:4180','X-CSRF-Token':session.csrf_token}});
 // Expiring the offline grant must not remove the single-author boundary for unsent evidence.
 await page.evaluate(async()=>{const db=await new Promise<IDBDatabase>(resolve=>{const r=indexedDB.open('shield-field-v1');r.onsuccess=()=>resolve(r.result)});await new Promise<void>(resolve=>{const tx=db.transaction('meta','readwrite'),s=tx.objectStore('meta'),r=s.get('actor');r.onsuccess=()=>s.put({...r.result,value:{...r.result.value,offline_until:0}});tx.oncomplete=()=>{db.close();resolve()}})});
 await page.goto('/login');await page.getByLabel('Identifier',{exact:true}).fill('reporter2@shield.demo');await page.getByLabel('Password',{exact:true}).fill(creds.password);await page.getByRole('button',{name:'Sign in',exact:true}).click();await expect(page.getByRole('alert')).toContainText('original author');
 await login(page);await page.goto(url);await page.getByRole('button',{name:'Sync now',exact:true}).click();await expect(page.getByRole('heading',{name:'Report received',exact:true})).toBeVisible();await expect.poll(async()=>(await store(page,'outbox')).length).toBe(0);
});

for(const status of [403,409,503])test('E03: '+status+' retains intent and automatic retry respects blocking/backoff',async({page,context})=>{
 await login(page);await context.setOffline(true);const url=await capture(page);const before=(await store(page,'outbox'))[0];let attempts=0;
 await context.route('**/api/v1/reports',async route=>{if(route.request().method()!=='POST')return route.continue();attempts++;await route.fulfill(problem(status))});
 await context.setOffline(false);await expect.poll(async()=>(await store(page,'outbox'))[0]?.attempts).toBe(1);const saved=(await store(page,'outbox'))[0];expect(saved.state).toBe(status===503?'queued':'blocked');expect(saved.payload).toEqual(before.payload);expect(saved.id).toBe(before.id);if(status===503){expect(saved.next_at).toBeGreaterThan(Date.now());expect(saved.next_at).toBeLessThanOrEqual(Date.now()+300000)}
 await foreground(page);await foreground(page);await page.waitForTimeout(250);expect(attempts).toBe(1);await context.unroute('**/api/v1/reports');await page.getByRole('button',{name:'Sync now',exact:true}).click();await expect(page.getByRole('heading',{name:'Report received',exact:true})).toBeVisible();expect(page.url()).toBe(url);await expect.poll(async()=>(await store(page,'outbox')).length).toBe(0);
});

test('E03: same-origin tabs serialize sending one saved command',async({page,context})=>{
 await login(page);await context.setOffline(true);const url=await capture(page);const second=await context.newPage();await second.goto(url);await expect(second.getByRole('heading',{name:'Saved on this device',exact:true})).toBeVisible();
 let sends=0,release!:()=>void;const gate=new Promise<void>(resolve=>release=resolve);
 await context.route('**/api/v1/reports',async route=>{if(route.request().method()!=='POST')return route.continue();sends++;const result=await route.fetch();await gate;await route.fulfill({response:result})});
 try{
  await context.setOffline(false);await expect.poll(()=>sends).toBe(1);await second.getByRole('button',{name:'Sync now',exact:true}).click();await foreground(page);await foreground(second);await page.waitForTimeout(250);expect(sends).toBe(1);release();
  await expect.poll(async()=>(await store(page,'outbox')).length).toBe(0);await expect(page.getByRole('heading',{name:'Report received',exact:true})).toBeVisible();await second.getByRole('button',{name:'Sync now',exact:true}).click();await expect(second.getByRole('heading',{name:'Report received',exact:true})).toBeVisible();
 }finally{release();await second.close()}
});

test('E03: manual retry waits for a background refresh instead of losing the click',async({page,context})=>{
 await login(page);await context.setOffline(true);await capture(page);let block=true,refreshWaiting=false,release!:()=>void;const gate=new Promise<void>(resolve=>release=resolve);
 await context.route('**/api/v1/reports*',async route=>{
  if(route.request().method()==='POST'&&block)return route.fulfill(problem(409));
  if(route.request().method()==='GET'&&block){refreshWaiting=true;await gate}
  return route.continue();
 });
 try{
  await context.setOffline(false);await expect.poll(()=>refreshWaiting).toBe(true);await expect.poll(async()=>(await store(page,'outbox'))[0]?.state).toBe('blocked');block=false;await page.getByRole('button',{name:'Sync now',exact:true}).click();release();
  await expect(page.getByRole('heading',{name:'Report received',exact:true})).toBeVisible();await expect.poll(async()=>(await store(page,'outbox')).length).toBe(0);
 }finally{release()}
});
