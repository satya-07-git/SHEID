import {authorization,clearProviderSession,untilAborted} from './auth';
export type Membership={site_id:string;role:string;site_name:string;capabilities?:string[];features?:Record<string,boolean>};
export type User={id:string;identifier:string;display_name:string;memberships:Membership[];csrf_token?:string;offline_until?:number;default_route?:string};
export class ApiError extends Error{constructor(public status:number,message:string){super(message)}}
let csrf='';
export function setCsrf(s:string){csrf=s}
export async function api<T=any>(path:string,options:RequestInit={},key?:string):Promise<T>{
 const headers=new Headers(options.headers);if(options.body&&!(options.body instanceof Blob))headers.set('Content-Type','application/json');
 if(options.method&&options.method!=='GET'){headers.set('X-CSRF-Token',csrf);if(key)headers.set('Idempotency-Key',key)}
 const controller=new AbortController();const abort=()=>controller.abort();options.signal?.addEventListener('abort',abort,{once:true});if(options.signal?.aborted)controller.abort();
 const timeout=30000+(options.body instanceof Blob?Math.ceil(options.body.size/(50*1024))*1000:0);
 const timer=setTimeout(abort,timeout);
 try{
  const bearer=await untilAborted(authorization,controller.signal);if(bearer)headers.set('Authorization',bearer);
  const res=await fetch(path.startsWith('/api/')?path:'/api/v1'+path,{...options,signal:controller.signal,headers,credentials:'same-origin'});
  const data=await res.json().catch(()=>{throw new ApiError(res.ok?0:res.status,'Could not read the server response. Local records are retained; retry with the same ID.')});
  if(!res.ok)throw new ApiError(res.status,data.detail||'Request could not be completed.');return data;
 }catch(e){if(e instanceof ApiError)throw e;throw new ApiError(0,'No server connection. Local records are retained.')}
 finally{clearTimeout(timer);options.signal?.removeEventListener('abort',abort)}
}
export const post=async(path:string,body:unknown,key:string=crypto.randomUUID())=>{const result=await api(path,{method:'POST',body:JSON.stringify(body)},key);if(path==='/session/logout')await clearProviderSession();return result};
export async function getSessionStatus():Promise<boolean>{const r=await api('/session/status');return Boolean(r.data?.authenticated)}
export async function getSession():Promise<User>{
 let r;
 try{r=await api('/session')}
 catch(error){
  // This read is safe to replay once after a transport failure. Never replay
  // provider code exchange, or retry an authentication/authorization denial.
  if(!(error instanceof ApiError)||error.status!==0)throw error;
  r=await api('/session');
 }
 setCsrf(r.data.csrf_token);return r.data;
}

export function validMediaBytesURL(id:string,url:unknown):url is string{
 return typeof id==='string'&&id.length>0&&!/[/?#]/.test(id)&&typeof url==='string'&&url.startsWith('/api/v1/media/'+id+'/bytes?');
}

/** Preserve original bytes while keeping every HTTPS response below function limits. */
export async function originalPhotoURL(id:string,signal?:AbortSignal):Promise<string>{
 const info=(await api('/media/'+id+'/download?variant=original',{signal})).data;
 const size=info.size_bytes,chunk=info.download_chunk_bytes;
 if(!Number.isInteger(size)||size<1||size>5*1024*1024||!Number.isInteger(chunk)||chunk<1||chunk>3*1024*1024)throw new ApiError(0,'Invalid photo download instructions.');
 if(!validMediaBytesURL(id,info.url))throw new ApiError(0,'Invalid private photo URL.');
 if(size<=chunk)return info.url;
 const controller=new AbortController(),abort=()=>controller.abort();
 signal?.addEventListener('abort',abort,{once:true});
 if(signal?.aborted)controller.abort();
 const timer=setTimeout(abort,60000);
 try{
  const bearer=await untilAborted(authorization,controller.signal);
  const parts:ArrayBuffer[]=[];
  for(let offset=0;offset<size;offset+=chunk){
   const response=await fetch(info.url+'&chunk_offset='+offset,{headers:bearer?{Authorization:bearer}:{},credentials:'same-origin',signal:controller.signal});
   if(response.status!==206)throw new ApiError(response.status,'Could not download the private original. Retry while connected.');
   const bytes=await response.arrayBuffer();
   if(bytes.byteLength!==Math.min(chunk,size-offset))throw new ApiError(0,'Photo download was incomplete. Retry.');
   parts.push(bytes);
  }
  if(controller.signal.aborted)throw new ApiError(0,'Photo download was cancelled.');
  const url=URL.createObjectURL(new Blob(parts,{type:info.mime}));
  if(signal){
   if(signal.aborted){URL.revokeObjectURL(url);throw new ApiError(0,'Photo download was cancelled.');}
   signal.addEventListener('abort',()=>URL.revokeObjectURL(url),{once:true});
  }
  return url;
 }catch(e){
  if(e instanceof ApiError)throw e;
  throw new ApiError(0,signal?.aborted?'Photo download was cancelled.':'No server connection. Local records are retained.');
 }finally{
  clearTimeout(timer);
  signal?.removeEventListener('abort',abort);
 }
}
