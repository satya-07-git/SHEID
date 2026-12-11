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
 buf.writeUInt32LE(16000,24);buf.writeUInt32LE(32000,28);buf.writeUInt16LE(2,32);buf.writeUInt16LE(16,34);
 buf.write('data',36);buf.writeUInt32LE(dataSize,40);
 return buf;
}
const sampleWav=makeSilentWav(16000);

async function login(page:Page,name:string){
 await page.goto('/login');
 await page.getByLabel('Identifier',{exact:true}).fill(name+'@shield.demo');
 await page.getByLabel('Password',{exact:true}).fill(creds.password);
 await page.getByRole('button',{name:'Sign in',exact:true}).click();
 await expect(page).not.toHaveURL(/\/login$/);
}

test('STT dictation: mobile layout, audio file transcription with timestamps/confidence, and offline safety',async({page,context})=>{
 await login(page,'reporter');
 await page.setViewportSize({width:360,height:800});
 await page.getByRole('button',{name:'No photo / unsafe to capture'}).click();
 await expect(page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).resolves.toBeTruthy();

 const dictateBtn=page.getByRole('button',{name:'Dictate',exact:true});
 await expect(dictateBtn).toBeVisible();
 const box=await dictateBtn.boundingBox();
 expect(box?.height).toBeGreaterThanOrEqual(48);

 await page.getByLabel('Dictation language').selectOption('hi');

 await page.route('**/api/v1/stt/transcribe',async route=>{
  await route.fulfill({
   status:200,
   contentType:'application/json',
   body:JSON.stringify({
    request_id:'test-stt-1',
    data:{
     text:'स्कूल के पास धूल',
     language:'hi',
     duration_s:1.0,
     confidence:0.93,
     engine:'shield_ctc',
     words:[
      {word:'स्कूल',start_s:0.08,end_s:0.32,confidence:0.94},
      {word:'धूल',start_s:0.56,end_s:0.88,confidence:0.92},
     ],
     segments:[
      {text:'स्कूल के पास धूल',start_s:0.08,end_s:0.88,confidence:0.93,language:'hi'},
     ],
    },
   }),
  });
 });

 const fileInput=page.locator('.stt-upload-button input[type="file"]');
 await fileInput.setInputFiles({
  name:'field-note.wav',
  mimeType:'audio/wav',
  buffer:sampleWav,
 });

 await expect(page.locator('textarea[name="description"]')).toHaveValue('स्कूल के पास धूल');
 await expect(page.getByText(/93% confidence/)).toBeVisible();
 await expect(page.getByText(/Timestamps \(1 segments, 2 words\)/)).toBeVisible();

 // Offline capture remains completely unblocked when connectivity drops.
 await context.setOffline(true);
 await page.getByLabel(/Landmark/).fill('SYNTHETIC stt report '+Date.now());
 await page.getByRole('button',{name:'Save report on this device'}).click();
 await expect(page).toHaveURL(/\/app\/reports\//);
 await expect(page.getByRole('heading',{name:'Saved on this device',exact:true})).toBeVisible();
});
