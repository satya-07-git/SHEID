import {test,expect,type BrowserContext,type Page} from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';

const root=path.resolve(import.meta.dirname,'../..');
const creds=JSON.parse(fs.readFileSync(path.join(root,'.runtime/demo-accounts.json'),'utf8'));
const photo=path.join(root,'.runtime/test-photo.png');
if(!fs.existsSync(photo))fs.writeFileSync(photo,Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=','base64'));
const base='http://127.0.0.1:4180';

async function login(page:Page,name:string){
 await page.goto('/login');
 await page.getByLabel('Identifier',{exact:true}).fill(name+'@shield.demo');
 await page.getByLabel('Password',{exact:true}).fill(creds.password);
 await page.getByRole('button',{name:'Sign in',exact:true}).click();
 await expect(page).not.toHaveURL(/\/login$/);
}

async function createOnlineReport(context:BrowserContext,landmark:string,coords?:{latitude:number;longitude:number;accuracy_m:number}){
 const session=(await (await context.request.get(base+'/api/v1/session')).json()).data;
 const siteId=session.memberships.find((m:any)=>m.role!=='tenant_admin').site_id;
 const res=await context.request.post(base+'/api/v1/reports',{
  data:{
   client_report_id:crypto.randomUUID(),
   site_id:siteId,
   category:'dust_event',
   observed_at:new Date().toISOString(),
   location:coords?{...coords,source:'device_gps'}:null,
   landmark_text:landmark,
   description:'Synthetic PRD gap verification observation.',
   schema_version:1,
   privacy_notice_version:'demo-1',
  },
  headers:{Origin:base,'X-CSRF-Token':session.csrf_token,'Idempotency-Key':crypto.randomUUID()},
 });
 expect(res.status()).toBe(201);
 return (await res.json()).data;
}

test('FR05 / FR11 / FR12 / Priority: reviewer sees AI status, original link, priority override, nearby repeat link, CSV export and printable summary',async({browser})=>{
 const repCtx=await browser.newContext({baseURL:base});
 const revCtx=await browser.newContext({baseURL:base,acceptDownloads:true});
 try{
  const repPage=await repCtx.newPage();
  await login(repPage,'reporter');
  await repPage.locator('input[type=file]').setInputFiles(photo);
  await repPage.getByRole('button',{name:'Continue',exact:true}).click();
  await repCtx.grantPermissions(['geolocation']);
  await repCtx.setGeolocation({latitude:22.1005,longitude:85.3805,accuracy:12});
  await repPage.getByRole('button',{name:'Use GPS',exact:true}).click();
  await expect(repPage.getByText(/Approximate device location/)).toBeVisible();
  const landmark1='SYNTHETIC FR11 primary '+Date.now();
  await repPage.getByLabel(/Landmark/).fill(landmark1);
  await repPage.getByRole('button',{name:'Save report on this device'}).click();
  await expect(repPage).toHaveURL(/\/app\/reports\//);
  const client1=repPage.url().split('/').pop()!;
  await repPage.getByRole('button',{name:'Sync now',exact:true}).click();
  await expect(repPage.getByRole('heading',{name:'Report received',exact:true})).toBeVisible();
  await expect(repPage.getByText('Photo received',{exact:true}).first()).toBeVisible();
  const r1=(await (await repCtx.request.get(base+'/api/v1/reports?mine=true&client_report_id='+client1)).json()).data[0];

  // Second independent report within 250m & 24h
  const landmark2='SYNTHETIC FR11 nearby '+Date.now();
  const r2=await createOnlineReport(repCtx,landmark2,{latitude:22.1010,longitude:85.3810,accuracy_m:15});

  const revPage=await revCtx.newPage();
  await login(revPage,'reviewer');
  await expect(revPage.getByText(/Rule priority active/)).toBeVisible();
  await expect(revPage.locator('.priority-badge').first()).toBeVisible();

  // FR12: CSV export from Queue
  const [download]=await Promise.all([
   revPage.waitForEvent('download'),
   revPage.getByRole('button',{name:'Export CSV'}).click(),
  ]);
  expect(download.suggestedFilename()).toContain('.csv');
  const csvPath=await download.path();
  const csvText=fs.readFileSync(csvPath!,'utf8');
  expect(csvText).toContain('Reports guide inspection. Photos do not establish AQI, legal violations or health outcomes.');
  expect(csvText).not.toContain('reporter@shield.demo');

  // Open primary case
  await revPage.goto('/console/cases/'+r1.case_id);
  // FR05: AI status, original upload link, boundary wording
  await expect(revPage.getByText('Disabled (human review only)')).toBeVisible();
  await expect(revPage.getByRole('link',{name:'Open original upload'})).toBeVisible();
  await expect(revPage.locator('.evidence-panel').getByText(/Reports guide inspection\. Photos do not establish AQI/)).toBeVisible();

  // FR11: Nearby repeat candidate appears & can be linked while retaining both reports
  const related=revPage.locator('.related-panel');
  await expect(related).toContainText(landmark2);
  await related.getByRole('button',{name:'Link as candidate'}).first().click();
  await related.getByLabel('Link reason').fill('Within 250m and 24h; keeping both reports separately reviewable.');
  await related.getByRole('button',{name:'Confirm candidate link'}).click();
  await expect(related.getByText(/Recorded candidate links/)).toBeVisible();
  await expect(related.getByText('Linked',{exact:true})).toBeVisible();

  // Priority override
  const prio=revPage.locator('.priority-panel');
  await prio.getByLabel('Priority band').selectOption('inspect_first');
  await prio.getByLabel('Override reason').fill('Near haul junction; prioritize field check.');
  await prio.getByRole('button',{name:'Save priority override'}).click();
  await expect(prio.getByText(/Priority overridden to/)).toBeVisible();

  // FR12: Printable case summary view
  await revPage.getByRole('button',{name:'Printable summary'}).click();
  const summary=revPage.locator('.summary-view');
  await expect(summary).toBeVisible();
  await expect(summary.getByText('Reports guide inspection. Photos do not establish AQI, legal violations or health outcomes.')).toBeVisible();
  await expect(summary.getByText('Omitted by policy')).toBeVisible();
  expect(await summary.textContent()).not.toContain('reporter@shield.demo');
  await revPage.getByRole('button',{name:'Back to review view'}).click();
 }finally{
  await repCtx.close();
  await revCtx.close();
 }
});

test('FR07: unable_to_access inspection lets reviewer re-assign inspection from inspected state',async({browser})=>{
 const repCtx=await browser.newContext({baseURL:base});
 const revCtx=await browser.newContext({baseURL:base});
 const inspCtx=await browser.newContext({baseURL:base});
 try{
  await login(await repCtx.newPage(),'reporter');
  const created=await createOnlineReport(repCtx,'SYNTHETIC FR07 unable_to_access '+Date.now());
  const revPage=await revCtx.newPage();
  await login(revPage,'reviewer');
  await revPage.goto('/console/cases/'+created.case_id);
  await revPage.getByLabel('Review note / location clarification').fill('Accept for access-check inspection.');
  await revPage.getByRole('button',{name:'Save human review'}).click();
  await revPage.getByLabel('Named assignee').selectOption(creds.accounts.find((x:any)=>x.identifier==='inspector@shield.demo').id);
  await revPage.getByLabel('Due time').fill('2026-12-12T15:00');
  await revPage.getByLabel('Instructions',{exact:true}).fill('Visit perimeter safely.');
  await revPage.getByRole('button',{name:'Assign inspector',exact:true}).click();
  await expect(revPage.getByText('Inspection assigned',{exact:true}).first()).toBeVisible();

  const inspPage=await inspCtx.newPage();
  await login(inspPage,'inspector');
  const ts=(await (await inspCtx.request.get(base+'/api/v1/tasks?mine=true')).json()).data;
  const task=ts.find((x:any)=>x.case_id===created.case_id);
  await inspPage.goto('/app/tasks/'+task.id);
  await inspPage.getByLabel('Visit finding').selectOption('unable_to_access');
  await inspPage.getByLabel('Observation / action note').fill('Gate locked during shift change.');
  await inspPage.getByRole('button',{name:'Save result on this device'}).click();
  await expect(inspPage).toHaveURL(/\/app\/sync/);
  await inspPage.getByRole('button',{name:'Sync now',exact:true}).click();
  await expect(inspPage.getByText('No queued operations',{exact:true})).toBeVisible();

  await revPage.reload();
  await expect(revPage.getByRole('heading',{name:'Assign inspection'})).toBeVisible();
  await revPage.getByLabel('Named assignee').selectOption(creds.accounts.find((x:any)=>x.identifier==='inspector@shield.demo').id);
  await revPage.getByLabel('Due time').fill('2026-12-13T10:00');
  await revPage.getByLabel('Instructions',{exact:true}).fill('Re-attempt inspection during daytime hours.');
  await revPage.getByRole('button',{name:'Assign inspector',exact:true}).click();
  await expect(revPage.getByText('Inspection assigned',{exact:true}).first()).toBeVisible();
 }finally{
  await repCtx.close();
  await revCtx.close();
  await inspCtx.close();
 }
});
