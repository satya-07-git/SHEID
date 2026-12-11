import {test,expect,type Page} from '@playwright/test';
import path from 'node:path';
const base=process.env.SHIELD_TEST_URL||'http://127.0.0.1:4180';
const actor='a1111111-1111-4111-8111-111111111111';
const site='b2222222-2222-4222-8222-222222222222';
const authUser='c3333333-3333-4333-8333-333333333333';
const session='d4444444-4444-4444-8444-444444444444';
const encode=(value:unknown)=>Buffer.from(JSON.stringify(value)).toString('base64url');
const accessToken=()=>encode({alg:'HS256',typ:'JWT'})+'.'+encode({sub:authUser,session_id:session,aud:'authenticated',iss:base+'/_provider/auth/v1',iat:Math.floor(Date.now()/1000),exp:Math.floor(Date.now()/1000)+3600})+'.fixture';
async function stubProvider(page:Page,{assigned=true}={}){
 let authenticated=false;const calls:{url:string;body:any;authorization:string|undefined}[]=[];
 await page.route('**/api/v1/auth/config',route=>route.fulfill({json:{data:{mode:'supabase',url:base+'/_provider',publishable_key:'sb_publishable_fixture',google_enabled:true,email_enabled:true}}}));
 await page.route('**/_provider/auth/v1/**',async route=>{
  const request=route.request();let body:any;try{body=request.postDataJSON()}catch{}
  calls.push({url:request.url(),body,authorization:request.headers()['authorization']});
  if(request.url().includes('/authorize'))return route.fulfill({contentType:'text/html',body:'<p>Fixture provider consent</p>'});
  if(request.url().includes('/verify')&&body?.token!=='12345678')return route.fulfill({status:403,json:{code:'otp_expired',msg:'Token has expired or is invalid'}});
  if(request.url().includes('/token')||request.url().includes('/verify')){authenticated=true;return route.fulfill({json:{access_token:accessToken(),refresh_token:'fixture-refresh-token',expires_in:3600,token_type:'bearer',user:{id:authUser,aud:'authenticated',email:'invited@example.test',email_confirmed_at:new Date().toISOString(),app_metadata:{provider:'email'},user_metadata:{role:'reviewer'},identities:[],created_at:new Date().toISOString()}}})}
  return route.fulfill({json:{}});
 });
 await page.route('**/api/v1/session',route=>{
  const authorization=route.request().headers()['authorization'];
  if(!authenticated||!authorization?.startsWith('Bearer '))return route.fulfill({status:401,json:{detail:'Sign in to send.'}});
  if(!assigned)return route.fulfill({status:403,json:{detail:'Access not configured. Ask your SHIELD coordinator to assign your account to a site.'}});
  return route.fulfill({json:{data:{id:actor,identifier:'invited@example.test',display_name:'Fixture reporter',csrf_token:'fixture-csrf',memberships:[{site_id:site,site_name:'Fixture site',role:'reporter'}]}}});
 });
 await page.route('**/api/v1/bootstrap?**',route=>route.fulfill({json:{data:{site_id:site,expires_at:new Date(Date.now()+86400000).toISOString(),schema_version:1}}}));
 return calls;
}

async function requestCode(page:Page){
 await page.getByLabel('Email address',{exact:true}).fill('invited@example.test');
 await page.getByRole('button',{name:'Send sign-in code',exact:true}).click();
 await expect(page.getByLabel('Verification code',{exact:true})).toBeVisible();
}
async function enterCode(page:Page,code='12345678'){
 await page.getByLabel('Verification code',{exact:true}).fill(code);
 await page.getByRole('button',{name:'Verify and sign in',exact:true}).click();
}

test('Email OTP identity reaches its server-resolved reporter workspace without a password',async({page})=>{
 const calls=await stubProvider(page);await page.goto('/login');
 await expect(page.getByRole('button',{name:'Sign in with Google'})).toBeVisible();
 await expect(page.getByLabel('Password',{exact:true})).toHaveCount(0);
 await requestCode(page);await enterCode(page);await expect(page).toHaveURL('/app/report');
 await expect(page.getByRole('heading',{name:'Report dust'})).toBeVisible();
 const verified=calls.find(call=>call.url.includes('/verify'));expect(verified?.body).toMatchObject({email:'invited@example.test',token:'12345678',type:'email'});
 expect(calls.some(call=>call.url.includes('grant_type=password'))).toBe(false);
 // User-editable metadata says reviewer; server permissions say reporter.
 await page.goto('/console/review');await expect(page.getByRole('heading',{name:'This page is not available'})).toBeVisible();
});

test('Google uses PKCE and exchanges its callback before opening a permitted workspace',async({page})=>{
 const calls=await stubProvider(page);await page.goto('/login');
 await page.getByRole('button',{name:'Sign in with Google'}).click();await expect(page).toHaveURL(/\/_provider\/auth\/v1\/authorize/);
 const authorization=new URL(page.url());expect(authorization.searchParams.get('provider')).toBe('google');expect(authorization.searchParams.get('code_challenge_method')).toBe('s256');
 expect(authorization.searchParams.get('redirect_to')).toBe(base+'/auth/callback');
 expect(authorization.searchParams.get('code_challenge')).toBeTruthy();expect(authorization.searchParams.get('prompt')).toBe('select_account');
 await page.goto('/auth/callback?code=fixture-single-use-code');await expect(page).toHaveURL('/app/report');
 const exchange=calls.find(call=>call.url.includes('grant_type=pkce'));expect(exchange?.body.auth_code).toBe('fixture-single-use-code');expect(exchange?.body.code_verifier).toBeTruthy();
});

test('Google callback survives one interrupted application session read without exchanging its code again',async({page})=>{
 const calls=await stubProvider(page);let reads=0;
 await page.route('**/api/v1/session',route=>{
  if(!route.request().headers()['authorization']?.startsWith('Bearer '))return route.fulfill({status:401,json:{detail:'Sign in to send.'}});
  if(++reads===1)return route.abort('connectionreset');
  return route.fulfill({json:{data:{id:actor,identifier:'invited@example.test',display_name:'Fixture reporter',csrf_token:'fixture-csrf',memberships:[{site_id:site,site_name:'Fixture site',role:'reporter'}]}}});
 });
 await page.goto('/login');await page.getByRole('button',{name:'Sign in with Google'}).click();
 await expect(page).toHaveURL(/\/_provider\/auth\/v1\/authorize/);
 await page.goto('/auth/callback?code=fixture-recoverable-code');
 await expect(page).toHaveURL('/app/report');
 expect(reads).toBe(2);
 expect(calls.filter(call=>call.url.includes('grant_type=pkce'))).toHaveLength(1);
});

test('A code-authenticated account without SHIELD access remains blocked',async({page})=>{
 await stubProvider(page,{assigned:false});await page.goto('/login');await requestCode(page);await enterCode(page);
 await expect(page.getByRole('alert')).toContainText('Access not configured');await expect(page).toHaveURL('/login');
});

test('Email codes are requested only for existing accounts and resend respects cooldown',async({page})=>{
 await page.clock.install();const calls=await stubProvider(page);await page.goto('/login');await requestCode(page);
 await expect(page.getByRole('status').filter({hasText:'If this email has an invited account'})).toBeVisible();
 const request=calls.find(call=>call.url.includes('/otp'));expect(request?.body.create_user).toBe(false);expect(request?.body.email).toBe('invited@example.test');
 await expect(page.getByRole('button',{name:/Resend code in/})).toBeDisabled();
 await page.clock.fastForward(61000);await page.getByRole('button',{name:'Resend code',exact:true}).click();
 await expect.poll(()=>calls.filter(call=>call.url.includes('/otp')).length).toBe(2);
});

test('Wrong or expired OTP cannot open a workspace and can be corrected',async({page})=>{
 await stubProvider(page);await page.goto('/login');await requestCode(page);await enterCode(page,'00000000');
 await expect(page.getByRole('alert')).toContainText('invalid or expired');await expect(page).toHaveURL('/login');
 await enterCode(page);await expect(page).toHaveURL('/app/report');
});

test('Changing email clears the prior code and verifies the new requested address',async({page})=>{
 await page.clock.install();const calls=await stubProvider(page);await page.goto('/login');await requestCode(page);
 await page.getByLabel('Verification code',{exact:true}).fill('87654321');await page.getByRole('button',{name:'Change email'}).click();
 await expect(page.getByLabel('Verification code',{exact:true})).toHaveCount(0);
 await page.getByLabel('Email address',{exact:true}).fill('another@example.test');await page.clock.fastForward(61000);
 await page.getByRole('button',{name:'Send sign-in code',exact:true}).click();await enterCode(page);
 await expect.poll(()=>calls.find(call=>call.url.includes('/verify'))?.body.email).toBe('another@example.test');await expect(page).toHaveURL('/app/report');
});

test('Unknown invited address does not reveal account existence',async({page})=>{
 await stubProvider(page);await page.route('**/_provider/auth/v1/otp',route=>route.fulfill({status:400,json:{code:'signup_disabled',msg:'Signups not allowed'}}));
 await page.goto('/login');await requestCode(page);await expect(page.getByRole('status').filter({hasText:'If this email has an invited account'})).toBeVisible();
 await expect(page.getByRole('alert')).toHaveCount(0);
});

test('Stalled authentication settings time out and a later settings request recovers',async({page})=>{
 await page.clock.install();let attempts=0;
 await page.route('**/api/v1/auth/config',route=>{attempts++;if(attempts===1)return;return route.fulfill({json:{data:{mode:'local'}}})});
 await page.goto('/login');await expect(page.getByText('Opening SHIELD…')).toBeVisible();
 await page.clock.fastForward(11000);
 await expect(page.getByRole('heading',{name:'Sign in to SHIELD'})).toBeVisible();
 await expect(page.getByLabel('Identifier',{exact:true})).toBeVisible();expect(attempts).toBeGreaterThanOrEqual(2);
});


test('OTP request timeout restores controls so the user can recover',async({page})=>{
 await page.clock.install();await stubProvider(page);await page.route('**/_provider/auth/v1/otp',()=>{});
 await page.goto('/login');await page.getByLabel('Email address',{exact:true}).fill('invited@example.test');
 await page.getByRole('button',{name:'Send sign-in code',exact:true}).click();await expect(page.getByRole('button',{name:'Sending code…'})).toBeDisabled();
 await page.clock.fastForward(31000);await expect(page.getByRole('alert')).toContainText('Could not request a code');
 await expect(page.getByRole('button',{name:'Send sign-in code',exact:true})).toBeEnabled();
});

test('Google and OTP sign-in reflow on a narrow phone and preserve keyboard access',async({page})=>{
 await stubProvider(page);await page.setViewportSize({width:360,height:800});await page.goto('/login');
 const google=page.getByRole('button',{name:'Sign in with Google'});await expect(google.locator('svg')).toBeVisible();
 await google.focus();await expect(google).toBeFocused();expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
 await page.screenshot({path:path.resolve(import.meta.dirname,'../../.runtime/google-otp-sign-in-mobile.png'),fullPage:true});
 await requestCode(page);await expect(page.getByLabel('Verification code',{exact:true})).toBeFocused();
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
 await page.screenshot({path:path.resolve(import.meta.dirname,'../../.runtime/google-otp-code-mobile.png'),fullPage:true});
});


test('Failed sign-in settings offer a working retry without reloading',async({page})=>{
 await stubProvider(page);let attempts=0;
 await page.route('**/api/v1/auth/config',route=>{attempts++;return attempts<=2?route.fulfill({status:503,json:{detail:'Unavailable'}}):route.fulfill({json:{data:{mode:'supabase',url:base+'/_provider',publishable_key:'sb_publishable_fixture',google_enabled:true,email_enabled:true}}})});
 await page.goto('/login');await page.getByRole('button',{name:'Retry sign-in options'}).click();
 await expect(page.getByRole('button',{name:'Sign in with Google'})).toBeEnabled();await expect(page.getByRole('alert')).toHaveCount(0);
});


test('Email delivery pending keeps code requests disabled instead of sending a magic link',async({page})=>{
 const calls=await stubProvider(page);
 await page.route('**/api/v1/auth/config',route=>route.fulfill({json:{data:{mode:'supabase',url:base+'/_provider',publishable_key:'sb_publishable_fixture',google_enabled:true,email_enabled:true,email_otp_enabled:false}}}));
 await page.goto('/login');await expect(page.getByRole('button',{name:'Sign in with Google'})).toBeEnabled();
 await expect(page.getByRole('button',{name:'Send sign-in code'})).toBeDisabled();await expect(page.getByText('Email codes are not available yet. Contact your coordinator.')).toBeVisible();
 expect(calls.filter(call=>call.url.includes('/otp'))).toHaveLength(0);
});

test('Eight-digit OTP with leading zero submits unchanged string',async({page})=>{
 await stubProvider(page);
 let verifiedToken='';
 await page.route('**/_provider/auth/v1/verify',async route=>{
  const body=route.request().postDataJSON();
  verifiedToken=String(body?.token||'');
  if(verifiedToken!=='01234567')return route.fulfill({status:403,json:{msg:'mismatch'}});
  return route.fulfill({json:{access_token:accessToken(),refresh_token:'r',expires_in:3600,token_type:'bearer',user:{id:authUser,aud:'authenticated',email:'invited@example.test',email_confirmed_at:new Date().toISOString()}}});
 });
 await page.route('**/api/v1/session',route=>{
  const auth=route.request().headers()['authorization'];
  if(!auth?.startsWith('Bearer '))return route.fulfill({status:401,json:{detail:'Sign in to send.'}});
  return route.fulfill({json:{data:{id:actor,identifier:'invited@example.test',display_name:'Fixture reporter',csrf_token:'fixture-csrf',memberships:[{site_id:site,site_name:'Fixture site',role:'reporter'}]}}});
 });
 await page.goto('/login');await requestCode(page);await enterCode(page,'01234567');
 await expect(page).toHaveURL('/app/report');
 expect(verifiedToken).toBe('01234567');
});

test('Leaving auth callback before code exchange finishes clears dangling provider session',async({page})=>{
 await stubProvider(page);
 let release!:()=>void;const gate=new Promise<void>(r=>release=r);let tokenHit=false;
 await page.route('**/_provider/auth/v1/token*',async route=>{
  tokenHit=true;await gate;
  return route.fulfill({json:{access_token:accessToken(),refresh_token:'r',expires_in:3600,token_type:'bearer',user:{id:authUser,aud:'authenticated',email:'invited@example.test',email_confirmed_at:new Date().toISOString()}}});
 });
 await page.goto('/login');
 await page.getByRole('button',{name:'Sign in with Google'}).click();
 await expect(page).toHaveURL(/\/_provider\/auth\/v1\/authorize/);
 await page.goto('/auth/callback?code=slow-code');
 await expect.poll(()=>tokenHit).toBe(true);
 await page.getByRole('link',{name:'Privacy'}).click();
 await expect(page).toHaveURL('/privacy');
 release();
 await expect.poll(async()=>page.evaluate(()=>Object.keys(localStorage).filter(k=>k.includes('auth-token')).map(k=>localStorage.getItem(k)))).toEqual([]);
});

test('Sign out recovers cleanly to login when server session already expired with 401',async({page})=>{
 await stubProvider(page);await page.goto('/login');await requestCode(page);await enterCode(page);
 await expect(page).toHaveURL('/app/report');
 await page.route('**/api/v1/session/logout',route=>route.fulfill({status:401,json:{detail:'Expired'}}));
 await page.getByRole('button',{name:'Sign out',exact:true}).click();
 await expect(page).toHaveURL('/login');
});

test('Verified pending recipient explicitly accepts an invitation before role routing',async({page})=>{
 await stubProvider(page,{assigned:false});let accepted=false;
 await page.route('**/api/v1/invitations/preview',route=>route.fulfill({json:{data:{email:'invited@example.test',role:'contractor',site_name:'Invited fixture site',status:'sent',csrf_token:'invitation-csrf'}}}));
 await page.route('**/api/v1/invitations/accept',route=>{expect(route.request().headers()['x-csrf-token']).toBe('invitation-csrf');accepted=true;return route.fulfill({json:{data:{accepted:true}}})});
 await page.route('**/api/v1/session',route=>accepted?route.fulfill({json:{data:{id:actor,identifier:'invited@example.test',display_name:'Invited contractor',csrf_token:'fixture-csrf',memberships:[{site_id:site,site_name:'Invited fixture site',role:'contractor'}]}}}):route.fulfill({status:403,json:{detail:'Access not configured.'}}));
 await page.route('**/api/v1/tasks?**',route=>route.fulfill({json:{data:[]}}));
 await page.goto('/login');await requestCode(page);await page.getByLabel('Verification code',{exact:true}).fill('12345678');await page.getByRole('button',{name:'Verify and sign in'}).click();
 await expect(page.getByRole('heading',{name:'Accept site invitation',exact:true})).toBeVisible();expect(accepted).toBe(false);await expect(page.getByText('invited@example.test',{exact:true})).toBeVisible();
 await page.getByRole('button',{name:'Accept invitation and continue'}).click();await expect(page).toHaveURL('/app/tasks');expect(accepted).toBe(true);await expect(page.getByRole('link',{name:'Report',exact:true})).toHaveCount(0);
});

test('Auth callback rejects fragment access_token/refresh_token links and stores no session',async({page})=>{
 const calls=await stubProvider(page,{assigned:false});
 let previewCalled=false;
 await page.route('**/api/v1/invitations/preview',route=>{previewCalled=true;return route.fulfill({status:401,json:{detail:'Unauthorized'}});});
 for (const url of [
  '/auth/callback#type=invite&access_token=x&refresh_token=y',
  '/auth/callback?type=invite#access_token=x&refresh_token=y',
 ]){
  await page.goto(url);
  await expect(page.getByRole('heading',{name:'Sign-in needs attention',exact:true})).toBeVisible();
  await expect(page.getByRole('alert')).toBeVisible();
  expect(previewCalled).toBe(false);
  expect(calls.filter(call=>call.url.includes('/_provider/auth/v1/'))).toHaveLength(0);
  const stored=await page.evaluate(()=>Object.keys(localStorage).filter(k=>k.includes('auth-token')).map(k=>localStorage.getItem(k)));
  expect(stored).toEqual([]);
 }
});
