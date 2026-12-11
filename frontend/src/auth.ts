import type {SupabaseClient} from '@supabase/supabase-js';
export type AuthConfig = {mode:'local'|'supabase';url?:string;publishable_key?:string;google_enabled?:boolean;email_enabled?:boolean;email_otp_enabled?:boolean};
let configRequest:Promise<AuthConfig>|undefined;
let clientRequest:Promise<SupabaseClient|null>|undefined;

export function authConfig():Promise<AuthConfig> {
  if(!configRequest){
    const controller=new AbortController();
    const timer=setTimeout(()=>controller.abort(),10000);
    configRequest=fetch('/api/v1/auth/config',{credentials:'same-origin',cache:'no-store',signal:controller.signal})
      .then(async response=>{if(!response.ok)throw new Error('Could not load sign-in settings. Reconnect and retry.');return (await response.json()).data as AuthConfig})
      .catch(error=>{configRequest=undefined;throw error})
      .finally(()=>clearTimeout(timer));
  }
  return configRequest;
}
/** Bound provider/configuration work as well as the final application request. */
export function untilAborted<T>(work:()=>Promise<T>,signal:AbortSignal):Promise<T> {
  return new Promise((resolve,reject)=>{
    const abort=()=>{signal.removeEventListener('abort',abort);reject(new DOMException('Request cancelled','AbortError'))};
    if(signal.aborted){abort();return;}
    signal.addEventListener('abort',abort,{once:true});
    work().then(value=>{signal.removeEventListener('abort',abort);resolve(value)},error=>{signal.removeEventListener('abort',abort);reject(error)});
  });
}
/** Bound provider requests while preserving SDK cancellation and session locking. */
async function providerFetch(input:RequestInfo|URL,init?:RequestInit):Promise<Response>{
 const controller=new AbortController();
 const caller=init?.signal||(input instanceof Request?input.signal:undefined);
 const abort=()=>controller.abort(caller?.reason);
 if(caller?.aborted)abort();else caller?.addEventListener('abort',abort,{once:true});
 const timer=setTimeout(()=>controller.abort(),30000);
 try{return await fetch(input,{...init,signal:controller.signal})}
 finally{clearTimeout(timer);caller?.removeEventListener('abort',abort)}
}
export async function authClient():Promise<SupabaseClient|null> {
  if(!clientRequest) clientRequest=(async()=>{
    const config=await authConfig();
    if(config.mode==='local')return null;
    if(!config.url||!config.publishable_key?.startsWith('sb_publishable_'))throw new Error('Supabase sign-in is not configured.');
    const {createClient}=await import('@supabase/supabase-js');
    return createClient(config.url,config.publishable_key,{global:{fetch:providerFetch},auth:{flowType:'pkce',detectSessionInUrl:false,persistSession:true,autoRefreshToken:true}});
  })().catch(error=>{clientRequest=undefined;throw error});
  return clientRequest;
}
export async function authorization():Promise<string|undefined> {
  const client=await authClient();
  if(!client)return undefined;
  const {data,error}=await client.auth.getSession();
  if(error)throw new Error('Sign-in could not be refreshed. Your saved work is retained.');
  return data.session?'Bearer '+data.session.access_token:undefined;
}
function clearStoredProviderTokens() {
  try {
    for (const key of Object.keys(localStorage)) {
      if (key.startsWith('sb-') && key.includes('-auth-token')) localStorage.removeItem(key);
    }
  } catch {
    // Ignore storage access errors when clearing local provider tokens.
  }
}

export async function clearProviderSession() {
  let client:SupabaseClient|null=null;
  try{client=await authClient()}catch{clearStoredProviderTokens();return}
  if(!client)return;
  if(navigator.onLine){
    const {error}=await client.auth.signOut({scope:'global'}).catch(()=>({error:new Error('Global sign-out failed.')}));
    if(!error)return;
  }
  await client.auth.signOut({scope:'local'}).catch(()=>undefined);
  clearStoredProviderTokens();
}
