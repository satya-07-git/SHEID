import {test,expect,type Page} from '@playwright/test';import fs from 'node:fs';import path from 'node:path';import {execFileSync} from 'node:child_process';
const root=path.resolve(import.meta.dirname,'../..'),creds=JSON.parse(fs.readFileSync(path.join(root,'.runtime/demo-accounts.json'),'utf8'));
async function login(page:Page,name:string){await page.goto('/login');await page.getByLabel('Identifier',{exact:true}).fill(name+'@shield.demo');await page.getByLabel('Password',{exact:true}).fill(creds.password);await page.getByRole('button',{name:'Sign in',exact:true}).click();await expect(page).not.toHaveURL(/\/login$/)}
function seedOwner(){execFileSync(path.join(root,'.venv/bin/python'),['-c',"import os,json,psycopg;from pathlib import Path;from urllib.parse import urlsplit;assert urlsplit(os.environ['ADMIN_DATABASE_URL']).path.startswith('/shield_access_check_');d=json.loads(Path('.runtime/demo-accounts.json').read_text());u=next(x['id'] for x in d['accounts'] if x['identifier']=='admin@shield.demo');c=psycopg.connect(os.environ['ADMIN_DATABASE_URL']);c.execute('INSERT INTO site_config_owners(tenant_id,site_id,user_id) SELECT tenant_id,site_id,user_id FROM memberships WHERE user_id=%s AND role=%s ON CONFLICT DO NOTHING',(u,'tenant_admin'));c.commit();c.close()"],{cwd:root,stdio:'pipe'})}
const optionalToolLabels=['Explainable inspection priority','Related observations','Approximate observation map','Visual-cue status'];
async function revokeExportGrant(admin:Page,reason:string){
 await admin.getByRole('button',{name:/Manage access for Reviewer · demo/,exact:true}).click();
 await admin.getByRole('textbox',{name:'Export grant reason',exact:true}).fill(reason);
 await admin.getByRole('button',{name:'Revoke export access',exact:true}).click();
 await expect(admin.getByRole('status').filter({hasText:'Separate export permission recorded'})).toBeVisible();
}
async function publishOptionalTools(admin:Page,enabled:boolean,changeReason:string,approvalReason:string){
 for(const label of optionalToolLabels){
  const checkbox=admin.getByRole('checkbox',{name:label,exact:true});
  if(enabled)await checkbox.check();else await checkbox.uncheck();
 }
 await admin.getByRole('textbox',{name:'Configuration change reason',exact:true}).fill(changeReason);
 await admin.getByRole('button',{name:'Submit configuration proposal'}).click();
 await expect(admin.getByRole('status').filter({hasText:'Proposal saved'})).toBeVisible();
 await admin.getByRole('textbox',{name:'Publication approval reason',exact:true}).fill(approvalReason);
 await admin.getByRole('button',{name:/Publish revision/}).last().click();
 await expect(admin.getByRole('status').filter({hasText:/revision .* published/})).toBeVisible();
}
test('E08 private export grant, actual CSV, printable snapshot and online revocation',async({browser})=>{
 const a=await browser.newContext(),r=await browser.newContext(),admin=await a.newPage(),review=await r.newPage();
 let grantActive=false;
 try{
  await login(review,'reviewer');await expect(review.getByRole('link',{name:'Exports',exact:true})).toHaveCount(0);await login(admin,'admin');await admin.getByRole('button',{name:/Manage access for Reviewer · demo/,exact:true}).click();await admin.getByRole('textbox',{name:'Export grant reason',exact:true}).fill('Synthetic browser explicit export');grantActive=true;await admin.getByRole('button',{name:'Grant export access',exact:true}).click();await expect(admin.getByRole('status').filter({hasText:'Separate export permission recorded'})).toBeVisible();
  await review.reload();await review.getByRole('link',{name:'Exports',exact:true}).click();await review.getByRole('button',{name:'Generate private export',exact:true}).click();await expect(review.getByRole('heading',{name:'Evidence summary',exact:true})).toBeVisible();const download=review.waitForEvent('download');await review.getByRole('button',{name:/Download CSV/}).first().click();const file=await download;expect(file.suggestedFilename()).toMatch(/\.csv$/);const stream=await file.createReadStream();const parts=[];for await(const part of stream!)parts.push(part);const csv=Buffer.concat(parts).toString();expect(csv).toContain('case_id,report_id,status');expect(csv).not.toContain('reporter_id');expect(csv).toContain('not AQI measurements');
  await revokeExportGrant(admin,'Synthetic browser grant revoked');grantActive=false;await review.getByRole('button',{name:/Download CSV/}).first().click();await expect(review.getByRole('alert')).toContainText('separate site export grant');
 }finally{
  try{if(grantActive)await revokeExportGrant(admin,'Cleanup: revoke export grant')}catch(e){console.error('Export grant cleanup failed:',e)}finally{await a.close();await r.close()}
 }
});
test('E07/E10/E17 optional tools publish, map links, unknown priority and unavailable model',async({browser})=>{
 seedOwner();const a=await browser.newContext(),r=await browser.newContext(),admin=await a.newPage(),review=await r.newPage();
 let toolsPublished=false;
 try{
  await login(admin,'admin');await admin.getByRole('link',{name:'Settings',exact:true}).click();toolsPublished=true;await publishOptionalTools(admin,true,'Synthetic optional tools','Synthetic owner approves optional tools');
  await login(review,'reviewer');await expect(review.getByText(/Inspection rule band/)).toBeVisible();await review.getByRole('link',{name:'Map',exact:true}).click();await expect(review.getByRole('heading',{name:'Observation map',exact:true})).toBeVisible();await expect(review.getByText('Reported observations; not a measured pollution surface',{exact:true})).toBeVisible();await review.getByRole('link',{name:'Review queue',exact:true}).click();await review.locator('.queue-list a').first().click();await expect(review.getByRole('heading',{name:'Inspection priority',exact:true})).toBeVisible();await expect(review.getByText(/needs_review/).first()).toBeVisible();await review.getByText('Visual-cue assistance',{exact:true}).click();await expect(review.getByText(/No evaluated, licensed local model/)).toBeVisible();await review.setViewportSize({width:360,height:800});expect(await review.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  // Restore tools through an approved new revision, retaining audit/history.
  await publishOptionalTools(admin,false,'Restore default-off tools','Restore approved defaults');toolsPublished=false;
  await review.reload();
  await expect(review.getByRole('link',{name:'Map',exact:true})).toHaveCount(0);
  await review.goto('/console/review');
  await expect(review.getByText('Needs review first, then received time / ID',{exact:true})).toBeVisible();
  await expect(review.locator('.queue-list')).toBeVisible();
  await expect(review.locator('.queue-list .small')).toHaveCount(0);
  await expect(review.locator('.queue-list')).not.toContainText('inspection-v1');
 }finally{
  try{if(toolsPublished){await admin.goto('/console/settings');await publishOptionalTools(admin,false,'Restore default-off tools','Restore approved defaults')}}catch(e){console.error('Optional tools cleanup failed:',e)}finally{await a.close();await r.close()}
 }
});
test('E12 local account security is honest and does not enroll a real factor',async({page})=>{
 await login(page,'reporter');
 await page.getByRole('link',{name:'Account security',exact:true}).click();
 await expect(page).toHaveURL('/account/security');
 await expect(page.getByText(/Local synthetic demo accounts do not enroll/)).toBeVisible();
 await page.goto('/account/security');
 await expect(page).toHaveURL('/account/security');
 await expect(page.getByRole('heading',{name:'Account security',exact:true})).toBeVisible();
 await expect(page.getByText(/Local synthetic demo accounts do not enroll/)).toBeVisible();
});
test('E16 default-off redirects to sign-in and opt-in explanation routes to implemented sign-in, help and privacy',async({page})=>{
 await page.goto('/');
 await expect(page).toHaveURL('/login');
 await page.goto('/about');
 await expect(page.getByRole('heading',{name:'Sign in to SHIELD',exact:true})).toBeVisible();
 await expect(page.getByRole('heading',{name:'Who uses it',exact:true})).toHaveCount(0);
 await page.route('**/api/v1/public/config',r=>r.fulfill({json:{data:{public_landing:true}}}));
 await page.goto('/');
 await expect(page).toHaveURL('/about');
 await expect(page.getByRole('heading',{name:'Who uses it',exact:true})).toBeVisible();
 await page.locator('main').getByRole('link',{name:'Help',exact:true}).click();
 await expect(page).toHaveURL('/help');
 await page.goto('/about');
 await expect(page).toHaveURL('/about');
 await expect(page.getByRole('heading',{name:'Who uses it',exact:true})).toBeVisible();
 await page.getByRole('link',{name:'Sign in',exact:true}).click();
 await expect(page).toHaveURL('/login');
});
