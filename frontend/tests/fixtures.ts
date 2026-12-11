import {expect,type Page} from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
import {execFileSync} from 'node:child_process';

export type DemoAccount={identifier:string;role:string|null;site:string;id:string};
export type DemoAccounts={password:string;accounts:DemoAccount[]};

export const root=path.resolve(import.meta.dirname,'../..');
const accountsPath=path.join(root,'.runtime/demo-accounts.json');
const testPhotoPath=path.join(root,'.runtime/test-photo.png');
const testPhotoBase64='iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=';

let cachedAccounts:DemoAccounts|null=null;

export function getDemoAccounts():DemoAccounts{
 if(cachedAccounts)return cachedAccounts;
 if(!fs.existsSync(accountsPath)){
  throw new Error(
   `Missing demo account fixtures at ${accountsPath}. Run "python3 scripts/setup.py" (with .runtime/env loaded) or "python3 scripts/check_access.py --suite browser" before running authenticated Playwright specs.`,
  );
 }
 cachedAccounts=JSON.parse(fs.readFileSync(accountsPath,'utf8')) as DemoAccounts;
 return cachedAccounts;
}

export function getAccount(name:string):DemoAccount{
 const identifier=`${name}@shield.demo`;
 const match=getDemoAccounts().accounts.find((account)=>account.identifier===identifier);
 if(!match){
  throw new Error(`Missing demo account "${identifier}" in ${accountsPath}.`);
 }
 return match;
}

export function getTestPhotoPath():string{
 if(!fs.existsSync(testPhotoPath)){
  fs.mkdirSync(path.dirname(testPhotoPath),{recursive:true});
  fs.writeFileSync(testPhotoPath,Buffer.from(testPhotoBase64,'base64'));
 }
 return testPhotoPath;
}

export function getTestPhotoBytes():Buffer{
 return fs.readFileSync(getTestPhotoPath());
}

export async function loginDemoUser(page:Page,name='reporter'){
 const creds=getDemoAccounts();
 await page.goto('/login');
 await page.getByLabel('Identifier',{exact:true}).fill(name+'@shield.demo');
 await page.getByLabel('Password',{exact:true}).fill(creds.password);
 await page.getByRole('button',{name:'Sign in',exact:true}).click();
 await expect(page).not.toHaveURL(/\/login$/);
}

export function resolvePython():string{
 if(process.env.SHIELD_PYTHON)return process.env.SHIELD_PYTHON;
 const candidates=process.platform==='win32'
  ?[path.join(root,'.venv/Scripts/python.exe'),path.join(root,'.venv/bin/python')]
  :[path.join(root,'.venv/bin/python'),path.join(root,'.venv/Scripts/python.exe')];
 for(const candidate of candidates){
  if(fs.existsSync(candidate))return candidate;
 }
 return process.platform==='win32'?'python':'python3';
}

export function assertDisposableLocalAdminDb():string{
 const dsn=process.env.ADMIN_DATABASE_URL;
 if(!dsn){
  throw new Error(
   'ADMIN_DATABASE_URL is required to seed site_config_owners. Run "python3 scripts/check_access.py --suite browser" or set ADMIN_DATABASE_URL to a disposable loopback PostgreSQL database.',
  );
 }
 let parsed:URL;
 try{
  parsed=new URL(dsn);
 }catch{
  throw new Error('ADMIN_DATABASE_URL must be a valid PostgreSQL connection URL.');
 }
 const host=parsed.hostname.replace(/^\[|\]$/g,'');
 if(!['postgres:','postgresql:'].includes(parsed.protocol)||!['127.0.0.1','localhost','::1'].includes(host)){
  throw new Error('Refusing to seed site_config_owners on a non-loopback database. Use a local disposable database.');
 }
 for(const key of parsed.searchParams.keys()){
  const lower=key.toLowerCase();
  if(lower==='host'||lower==='hostaddr'){
   throw new Error('Refusing ADMIN_DATABASE_URL with host or hostaddr query overrides.');
  }
 }
 if(!parsed.pathname||parsed.pathname==='/'){
  throw new Error('ADMIN_DATABASE_URL must include a database name.');
 }
 return parsed.pathname;
}

export function seedConfigOwner():boolean{
 assertDisposableLocalAdminDb();
 getDemoAccounts();
 const script=[
  'import os, json, psycopg',
  'from pathlib import Path',
  "d = json.loads(Path('.runtime/demo-accounts.json').read_text())",
  "u = next(x['id'] for x in d['accounts'] if x['identifier'] == 'admin@shield.demo')",
  "c = psycopg.connect(os.environ['ADMIN_DATABASE_URL'])",
  "cur = c.execute('INSERT INTO site_config_owners(tenant_id,site_id,user_id) SELECT tenant_id,site_id,user_id FROM memberships WHERE user_id=%s AND role=%s ON CONFLICT DO NOTHING RETURNING user_id', (u, 'tenant_admin'))",
  'inserted = cur.fetchone() is not None',
  'c.commit()',
  'c.close()',
  "print('1' if inserted else '0')",
 ].join(';');
 const out=execFileSync(resolvePython(),['-c',script],{cwd:root,stdio:['ignore','pipe','pipe'],encoding:'utf8'});
 return out.trim()==='1';
}

export function unseedConfigOwner(){
 assertDisposableLocalAdminDb();
 getDemoAccounts();
 const script=[
  'import os, json, psycopg',
  'from pathlib import Path',
  "d = json.loads(Path('.runtime/demo-accounts.json').read_text())",
  "u = next(x['id'] for x in d['accounts'] if x['identifier'] == 'admin@shield.demo')",
  "c = psycopg.connect(os.environ['ADMIN_DATABASE_URL'])",
  "c.execute('DELETE FROM site_config_owners WHERE user_id=%s', (u,))",
  'c.commit()',
  'c.close()',
 ].join(';');
 execFileSync(resolvePython(),['-c',script],{cwd:root,stdio:['ignore','pipe','pipe']});
}
