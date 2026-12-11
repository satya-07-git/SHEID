import {test,expect,type Page} from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';

const root=path.resolve(import.meta.dirname,'../..');
const creds=JSON.parse(fs.readFileSync(path.join(root,'.runtime/demo-accounts.json'),'utf8'));
const base='http://127.0.0.1:4180';

function makeSilentWav(samples=16000){
 const dataSize=samples*2;
 const buf=Buffer.alloc(44+dataSize);
 buf.write('RIFF',0);buf.writeUInt32LE(36+dataSize,4);buf.write('WAVE',8);
 buf.write('fmt ',12);buf.writeUInt32LE(16,16);buf.writeUInt16LE(1,20);buf.writeUInt16LE(1,22);
 buf.writeUInt32LE(8000,24);buf.writeUInt32LE(16000,28);buf.writeUInt16LE(2,32);buf.writeUInt16LE(16,34);
 buf.write('data',36);buf.writeUInt32LE(dataSize,40);
 return buf;
}
const silentWav=makeSilentWav(16000);

async function login(page:Page,name:string){
 await page.goto('/login');
 await page.getByLabel('Identifier',{exact:true}).fill(name+'@shield.demo');
 await page.getByLabel('Password',{exact:true}).fill(creds.password);
 await page.getByRole('button',{name:'Sign in',exact:true}).click();
 await expect(page).not.toHaveURL(/\/login$/);
}

async function mockSpeech(page:Page){
 await page.addInitScript(()=>{
  (window as any).__spoken=[];
  (window as any).SpeechSynthesisUtterance=class{
   text:string;lang='';onend:any=null;onerror:any=null;
   constructor(t:string){this.text=t}
  };
  Object.defineProperty(window,'speechSynthesis',{
   configurable:true,
   value:{
    speak(u:any){(window as any).__spoken.push({text:u.text,lang:u.lang})},
    cancel(){},
   },
  });
 });
}

test('Voice readout: language persistence, mobile layout, 48px touch targets, and speechSynthesis fallback',async({page,context})=>{
 await mockSpeech(page);
 await login(page,'reporter');
 await page.setViewportSize({width:360,height:800});
 await expect(page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).resolves.toBeTruthy();

 const langSelect=page.getByLabel('Voice readout language');
 await langSelect.selectOption('ory');
 await page.reload();
 await expect(page.getByLabel('Voice readout language')).toHaveValue('ory');

 // 48px touch target check for Listen button in .field-content
 const listenBtn=page.getByRole('button',{name:'Listen to step guidance'});
 await expect(listenBtn).toBeVisible();
 const box=await listenBtn.boundingBox();
 expect(box?.height).toBeGreaterThanOrEqual(48);

 // Static guidance fallback (no static audio pack or offline) invokes speechSynthesis in Odia (or-IN)
 await listenBtn.click();
 await expect(page.getByRole('button',{name:'Stop'})).toBeVisible();
 await expect(page.getByText('Device voice')).toBeVisible();
 const spoken=await page.evaluate(()=>(window as any).__spoken);
 expect(spoken).toHaveLength(1);
 expect(spoken[0].lang).toBe('or-IN');
 await page.getByRole('button',{name:'Stop'}).click();
 await expect(page.getByRole('button',{name:'Listen to step guidance'})).toBeVisible();

 // Core offline capture & save stays completely unblocked
 await context.setOffline(true);
 await page.getByRole('button',{name:'No photo / unsafe to capture'}).click();
 await page.getByLabel(/Landmark/).fill('SYNTHETIC voice fallback '+Date.now());
 await page.getByRole('button',{name:'Save report on this device'}).click();
 await expect(page).toHaveURL(/\/app\/reports\//);
 await expect(page.getByRole('heading',{name:'Saved on this device',exact:true})).toBeVisible();
});

test('Voice readout: OmniVoice server WAV is cached in IndexedDB and replays offline, with 503 fallback on reviewer console',async({browser})=>{
 const repCtx=await browser.newContext({baseURL:base});
 const revCtx=await browser.newContext({baseURL:base});
 try{
  const repPage=await repCtx.newPage();
  await mockSpeech(repPage);
  await login(repPage,'reporter');
  await repPage.getByLabel('Voice readout language').selectOption('ory');

  await repPage.getByRole('button',{name:'No photo / unsafe to capture'}).click();
  await repPage.getByLabel(/Landmark/).fill('SYNTHETIC voice cache '+Date.now());
  await repPage.getByRole('button',{name:'Save report on this device'}).click();
  await expect(repPage).toHaveURL(/\/app\/reports\//);
  await repPage.getByRole('button',{name:'Sync now',exact:true}).click();
  await expect(repPage.getByRole('heading',{name:'Report received',exact:true})).toBeVisible();

  const clientId=repPage.url().split('/').pop()!;
  const r1=(await (await repCtx.request.get(base+'/api/v1/reports?mine=true&client_report_id='+clientId)).json()).data[0];

  let audioHits=0;
  await repCtx.route('**/api/v1/reports/*/audio*',async route=>{
   audioHits++;
   expect(route.request().url()).toContain('lang=ory');
   await route.fulfill({status:200,contentType:'audio/wav',headers:{'X-Voice-Engine':'omnivoice'},body:silentWav});
  });

  await repPage.getByRole('button',{name:'Listen to receipt status'}).click();
  await expect.poll(()=>audioHits).toBe(1);
  await expect(repPage.getByText('OmniVoice')).toBeVisible();
  await repPage.getByRole('button',{name:'Stop'}).click();

  // Verify blob persisted in Dexie audioCache
  const cacheRows=await repPage.evaluate(async()=>{
   const db=await new Promise<IDBDatabase>((resolve,reject)=>{const r=indexedDB.open('shield-field-v1');r.onsuccess=()=>resolve(r.result);r.onerror=()=>reject(r.error)});
   return new Promise<any[]>((resolve,reject)=>{const tx=db.transaction('audioCache','readonly');const req=tx.objectStore('audioCache').getAll();req.onsuccess=()=>{db.close();resolve(req.result)};req.onerror=()=>reject(req.error)});
  });
  expect(cacheRows.some(x=>x.resource_id===r1.id&&x.lang==='ory'&&x.kind==='report')).toBeTruthy();

  // Offline replay must use IndexedDB cache without hitting server
  await repCtx.setOffline(true);
  await repPage.getByRole('button',{name:'Listen to receipt status'}).click();
  await expect(repPage.getByText('Cached voice')).toBeVisible();
  expect(await repPage.evaluate(()=>(window as any).__spoken.length)).toBe(0);
  expect(audioHits).toBe(1);

  // Reviewer case audio 503 falls back cleanly to speechSynthesis without blocking review
  const revPage=await revCtx.newPage();
  await mockSpeech(revPage);
  await login(revPage,'reviewer');
  await revPage.route('**/api/v1/cases/*/audio*',route=>route.fulfill({status:503,contentType:'application/problem+json',body:JSON.stringify({detail:'OmniVoice engine unavailable'})}));
  await revPage.goto('/console/cases/'+r1.case_id);
  await revPage.getByRole('button',{name:'Listen to case summary'}).click();
  await expect(revPage.getByText('Device voice')).toBeVisible();
  const revSpoken=await revPage.evaluate(()=>(window as any).__spoken);
  expect(revSpoken.length).toBeGreaterThanOrEqual(1);
  expect(revSpoken[0].text).toContain('Reports guide inspection');
 }finally{
  await repCtx.close();
  await revCtx.close();
 }
});
