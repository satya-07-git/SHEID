import {useEffect,useState} from 'react';
import {authClient} from './auth';import {getSession,type User} from './api';
export function AccountSecurity({onSession}:{onSession:(u:User)=>Promise<void>}){
 const [factors,setFactors]=useState<{id:string;status:string;friendly_name?:string}[]>([]),[enrollment,setEnrollment]=useState<{id:string;totp:{qr_code:string;secret:string}}|null>(null),[code,setCode]=useState(''),[selected,setSelected]=useState(''),[error,setError]=useState(''),[message,setMessage]=useState(''),[busy,setBusy]=useState(false),[local,setLocal]=useState(false),[aal,setAal]=useState('');
 async function load(){const client=await authClient();if(!client){setLocal(true);return}const [{data,error},assurance]=await Promise.all([client.auth.mfa.listFactors(),client.auth.mfa.getAuthenticatorAssuranceLevel()]);if(error)throw error;setFactors(data.all.filter(f=>f.factor_type==='totp'));setSelected(data.totp.find(f=>f.status==='verified')?.id||'');setAal(assurance.data?.currentLevel||'aal1')}
 useEffect(()=>{void load().catch(e=>setError(e.message))},[]);
 async function run(action:()=>Promise<void>){if(busy)return;setBusy(true);setError('');setMessage('');try{await action()}catch(e){setError((e as Error).message)}finally{setBusy(false)}}
 async function enroll(){await run(async()=>{const c=await authClient();if(!c)return;const {data,error}=await c.auth.mfa.enroll({factorType:'totp',friendlyName:'SHIELD authenticator'});if(error)throw error;setEnrollment(data);setSelected(data.id);setCode('')})}
 async function verify(){await run(async()=>{const c=await authClient();if(!c)return;const {error}=await c.auth.mfa.challengeAndVerify({factorId:enrollment?.id||selected,code});if(error)throw error;setEnrollment(null);setCode('');await load();await onSession(await getSession());setMessage('Authenticator verified. This session has stronger authentication.')})}
 async function remove(id:string){
  await run(async()=>{
   const c=await authClient();
   if(!c)return;
   const {error}=await c.auth.mfa.unenroll({factorId:id});
   if(error)throw error;
   if(enrollment?.id===id)setEnrollment(null);
   const {error:refreshError}=await c.auth.refreshSession();
   await load();
   await onSession(await getSession());
   if(refreshError)throw refreshError;
   setMessage('Authenticator removed. Other account access remains governed by your site roles.');
  });
 }
 return <div className="reading"><h1>Account security</h1><p>Set up an authenticator you control. Save your recovery arrangements with your project identity administrator before relying on a single device. This page never grants a site role.</p>{error&&<p className="notice error" role="alert">{error}</p>}{message&&<p className="notice" role="status">{message}</p>}{local?<p>Authenticator setup is available with hosted managed sign-in. Local synthetic demo accounts do not enroll real factors.</p>:<><p>Current authentication level: {aal||'Loading'}</p>{!enrollment&&!factors.some(f=>f.status==='verified')&&<button className="button" disabled={busy} onClick={()=>void enroll()}>Set up authenticator</button>}{enrollment&&<section className="panel"><h2>Scan with your authenticator</h2><img width="240" height="240" alt="Authenticator enrollment QR code; keep private" src={enrollment.totp.qr_code.startsWith('data:')?enrollment.totp.qr_code:'data:image/svg+xml;charset=utf-8,'+encodeURIComponent(enrollment.totp.qr_code)}/><details><summary>Manual setup key</summary><code>{enrollment.totp.secret}</code></details><p>Confirm a generated code to enable the factor. Until verified, setup is incomplete.</p><button className="button secondary" disabled={busy} onClick={()=>void remove(enrollment.id)}>Cancel authenticator setup</button></section>}{(enrollment||factors.some(f=>f.status==='verified'))&&<form className="panel access-form" onSubmit={e=>{e.preventDefault();void verify()}}>{!enrollment&&<label>Authenticator<select value={selected} onChange={e=>setSelected(e.target.value)}>{factors.filter(f=>f.status==='verified').map(f=><option key={f.id} value={f.id}>{f.friendly_name||'Authenticator'}</option>)}</select></label>}<label>Authenticator code<input autoComplete="one-time-code" inputMode="numeric" pattern="[0-9]{6}" maxLength={6} required value={code} onChange={e=>setCode(e.target.value)}/></label><button className="button" disabled={busy||code.length!==6}>Verify authenticator</button></form>}{factors.filter(f=>!enrollment||f.id!==enrollment.id).map(f=><article className="panel" key={f.id}><p>{f.friendly_name||'Authenticator'} · {f.status}</p><button className="button secondary" disabled={busy||(f.status==='verified'&&aal!=='aal2')} onClick={()=>void remove(f.id)}>Remove {f.status==='verified'?'verified':'unfinished'} authenticator</button>{f.status==='verified'&&aal!=='aal2'&&<p>Verify a code before removing a verified factor.</p>}</article>)}</>}</div>
}
