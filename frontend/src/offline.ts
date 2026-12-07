import Dexie,{type Table} from 'dexie';
import {api,post,getSession,ApiError,type User} from './api';
import {t} from './i18n';
export type LocalFile={id:string;blob:Blob;name:string;mime:string;state?:string;media_id?:string;error?:string};
export type Draft={id:string;owner:string;site_id:string;category:string;observed_at:string;landmark_text:string;description:string;location?:{longitude:number;latitude:number;accuracy_m:number;source:string};files:LocalFile[];state:string;created_at:string;receipt?:any;server?:any};
export type Op={id:string;owner:string;kind:'report'|'result';aggregate:string;payload:any;files:LocalFile[];state:string;attempts:number;next_at:number;created_at:string;error?:string;report_id?:string;task_id?:string;result?:any;closure?:any;closure_id?:string};
class FieldDB extends Dexie{
 meta!:Table<{key:string;value:any},string>;drafts!:Table<Draft,string>;outbox!:Table<Op,string>;tasks!:Table<{id:string;owner:string;data:any;refreshed_at:string},string>;
 constructor(){super('shield-field-v1');this.version(1).stores({meta:'key',drafts:'id,owner,state',outbox:'id,owner,aggregate,state',tasks:'id,owner'})}
}
export const db=new FieldDB();
export const readMeta=async(key:string)=>(await db.meta.get(key))?.value;
export const putMeta=(key:string,value:any)=>db.meta.put({key,value});
export async function cacheUser(u:User){const {csrf_token,...safe}=u;await putMeta('actor',{...safe,offline_until:Date.now()+24*3600000});return safe}
export async function cachedUser():Promise<User|null>{const u=await readMeta('actor');return u&&u.offline_until>Date.now()?u:null}
export async function prepare(u:User){
 const site=u.memberships.find(m=>m.role!=='tenant_admin')?.site_id;if(!site)return;
 await ensureOfflineShell();
 const config=(await api('/bootstrap?site_id='+site)).data;
 await putMeta('config:'+u.id,config);
 if(u.memberships.some(m=>['inspector','contractor'].includes(m.role))){const ts=(await api('/tasks?mine=true')).data;await db.tasks.bulkPut(ts.map((t:any)=>({id:t.id,owner:u.id,data:t,refreshed_at:new Date().toISOString()})))}
 if(navigator.storage?.persist)await navigator.storage.persist().catch(()=>false);
}
export async function offlineShellReady():Promise<boolean>{
 const worker=navigator.serviceWorker?.controller;if(!worker)return false;
 return new Promise(resolve=>{const channel=new MessageChannel();const timer=setTimeout(()=>{channel.port1.close();resolve(false)},3000);channel.port1.onmessage=e=>{clearTimeout(timer);channel.port1.close();resolve(e.data?.ready===true)};worker.postMessage({type:'CHECK_OFFLINE_SHELL'},[channel.port2])});
}
async function ensureOfflineShell(){
 if(!('serviceWorker' in navigator))throw new Error(t('error.shell'));
 await navigator.serviceWorker.register('/sw.js');
 // Installation and control can complete after sign-in. Bound the wait so a failed cache is visible.
 for(let attempt=0;attempt<30;attempt++){
  if(await offlineShellReady())return;
  await new Promise(resolve=>setTimeout(resolve,100));
 }
 throw new Error(t('error.shell'));
}
export function makeDraft(u:User):Draft{return {id:crypto.randomUUID(),owner:u.id,site_id:u.memberships.find(m=>m.role!=='tenant_admin')?.site_id||'',category:'dust_event',observed_at:new Date().toISOString(),landmark_text:'',description:'',files:[],state:'draft',created_at:new Date().toISOString()}}
export function toFiles(list:FileList|null):LocalFile[]{return Array.from(list||[]).map(f=>({id:crypto.randomUUID(),blob:f,name:f.name,mime:f.type,state:'local'}))}
export async function saveDraft(draft:Draft){await db.transaction('rw',db.drafts,db.meta,async()=>{
 const old=await db.drafts.get(draft.id);
 // A late autosave or another open tab must never turn queued/received evidence back into a draft.
 if(old&&(old.owner!==draft.owner||old.state!=='draft'))return;
 await db.drafts.put(draft);await putMeta('working:'+draft.owner,draft.id);
})}
export function usableLocation(location:Draft['location']):boolean{
 return !!location&&Number.isFinite(location.longitude)&&Math.abs(location.longitude)<=180&&Number.isFinite(location.latitude)&&Math.abs(location.latitude)<=90&&Number.isFinite(location.accuracy_m)&&location.accuracy_m>=0&&location.accuracy_m<=100000&&['device_gps','manual_pin'].includes(location.source);
}
export function validatePhotos(files:LocalFile[]){
 if(files.length>3||files.some(f=>!['image/jpeg','image/png'].includes(f.mime)||f.blob.size===0||f.blob.size>5242880))throw new Error(t('error.photos'));
}
function reportPayload(draft:Draft){return {client_report_id:draft.id,site_id:draft.site_id,category:draft.category,observed_at:draft.observed_at,location:draft.location||null,landmark_text:draft.landmark_text,description:draft.description,schema_version:1,privacy_notice_version:'demo-1'}}
export async function queueReport(draft:Draft){
 if(!draft.landmark_text.trim()&&!usableLocation(draft.location))throw new Error(t('error.requiredLocation'));
 if(draft.location&&!usableLocation(draft.location))throw new Error(t('error.location'));
 if(draft.description.length>2000||draft.landmark_text.length>500||!['dust_event','road_condition','other'].includes(draft.category))throw new Error(t('error.fields'));
 const observed=Date.parse(draft.observed_at);if(!Number.isFinite(observed)||observed>Date.now()+86400000)throw new Error(t('error.time'));
 validatePhotos(draft.files);
 await db.transaction('rw',db.drafts,db.outbox,db.meta,async()=>{
  const old=await db.drafts.get(draft.id);const op=await db.outbox.get(draft.id);
  if(old&&(old.owner!==draft.owner||old.site_id!==draft.site_id))throw new Error(t('error.owner'));
  if(old&&old.state!=='draft')throw new Error(t('error.alreadySaved'));
  await db.drafts.put({...draft,state:old?.receipt?'received':'queued'});
  if(!op)await db.outbox.put({id:draft.id,owner:draft.owner,aggregate:draft.id,kind:'report',payload:reportPayload(draft),files:[],state:'queued',attempts:0,next_at:0,created_at:draft.created_at});
  else await db.outbox.update(op.id,{state:'queued',next_at:0,error:undefined});
  await db.meta.delete('working:'+draft.owner);
 });
}
export async function queueResult(u:User,task:any,payload:any,files:LocalFile[],closure:any){
 const aggregate=task.id+':'+task.version;
 let id='';
 await db.transaction('rw',db.outbox,db.meta,async()=>{
  const old=await db.outbox.where('aggregate').equals(aggregate).first();if(old)throw new Error('This task version already has saved intent. Open Sync to inspect it before creating another command.');
  id=crypto.randomUUID();await db.outbox.put({id,owner:u.id,aggregate,kind:'result',payload,files,state:'queued',attempts:0,next_at:0,created_at:new Date().toISOString(),task_id:task.id,report_id:task.primary_report_id,closure,closure_id:crypto.randomUUID()});await db.meta.delete('taskwork:'+u.id+':'+task.id);
 });return id;
}
let syncing=false;
let currentSync:Promise<void>|null=null;
let queuedManualOwner:string|null=null;
export const syncEvents=new EventTarget();
const syncChannel=typeof BroadcastChannel!=='undefined'?new BroadcastChannel('shield-sync-events'):null;
if(syncChannel)syncChannel.onmessage=()=>syncEvents.dispatchEvent(new Event('change'));
const emit=()=>{syncEvents.dispatchEvent(new Event('change'));syncChannel?.postMessage('change')};
async function pauseForSignIn(owner:string,message:string){
 await db.transaction('rw',db.outbox,db.meta,async()=>{
  await putMeta('sync-pause:'+owner,message);
  await db.outbox.where('owner').equals(owner).filter(op=>op.state!=='blocked').modify({state:'auth_required',error:message});
 });emit();
}
export async function resumeSync(owner:string){
 await db.transaction('rw',db.outbox,db.meta,async()=>{
  await db.meta.delete('sync-pause:'+owner);
  await db.outbox.where('owner').equals(owner).filter(op=>op.state==='auth_required').modify({state:'queued',next_at:0,error:undefined});
 });emit();
}
async function uploadFiles(files:LocalFile[],rid:string,purpose:string,task?:string,persist?:(files:LocalFile[])=>Promise<any>){
 for(const f of files){
  if(f.state==='ready')continue;
  const r=(await post('/reports/'+rid+'/media',{client_media_id:f.id,mime:f.mime,size_bytes:f.blob.size,purpose,...(task?{task_id:task}:{})},f.id)).data;
  f.media_id=r.media_id;f.state=r.state;await persist?.(files);
  if(['reserved','uploading'].includes(r.state))await api(r.upload_url,{method:'PUT',body:f.blob,headers:{'Content-Type':f.mime}});
  await post('/media/'+r.media_id+'/complete',{},f.id);
  const path=task?'/tasks/'+task:'/reports/'+rid;
  for(let n=0;n<10;n++){
   const view=(await api(path)).data;const m=view.media.find((m:any)=>m.id===f.media_id);f.state=m?.state||'quarantined';await persist?.(files);
   if(f.state==='ready')break;if(f.state==='rejected'){f.error='Photo rejected. Replace it; the report is retained.';await persist?.(files);throw new ApiError(422,f.error)}
   await new Promise(r=>setTimeout(r,200));
  }
  if(f.state!=='ready')throw new ApiError(503,'Report received; photo validation is still pending. Retry shortly.');
 }
 return files.map(f=>f.media_id!);
}
async function sendQueued(owner:string,manual:boolean){
 if(!manual&&await readMeta('sync-pause:'+owner))return;
 const ops=(await db.outbox.where('owner').equals(owner).toArray()).filter(op=>manual||(op.state!=='blocked'&&op.state!=='auth_required'&&op.next_at<=Date.now())).sort((a,b)=>a.created_at.localeCompare(b.created_at)||a.id.localeCompare(b.id)).slice(0,50);
 if(!ops.length&&!manual)return;
 let u:User;
 try{u=await getSession();if(u.id!==owner)throw new ApiError(403,'Sign in as the original author to send these records.')}catch(e){if(e instanceof ApiError&&[401,403].includes(e.status))await pauseForSignIn(owner,e.message);throw e}
 await cacheUser(u);await resumeSync(owner);
 for(const op of ops){
  try{
   await db.outbox.update(op.id,{state:'sending',error:undefined});emit();
   if(op.kind==='report'){
    const draft=await db.drafts.get(op.aggregate);
    if(!draft||draft.owner!==owner)throw new ApiError(409,'Saved source is unavailable for this author. Keep this operation and reconcile it.');
    if(!draft.receipt){
     // Upgrade legacy outbox entries once, before any network write. New entries snapshot at save.
     if(!op.payload?.client_report_id){op.payload=reportPayload(draft);await db.outbox.update(op.id,{payload:op.payload})}
     const receipt=(await post('/reports',op.payload,op.id)).data;
     await db.drafts.update(draft.id,{receipt,state:'received'});draft.receipt=receipt;emit();
    }
    await uploadFiles(draft.files,draft.receipt.report_id,'source',undefined,files=>db.drafts.update(draft.id,{files}));
    const server=(await api('/reports/'+draft.receipt.report_id)).data;await db.drafts.update(draft.id,{server,state:'received'});
   }else{
    if(!op.result){
     const isAction=op.payload.action_type!==undefined;
     const ids=await uploadFiles(op.files,op.report_id!,isAction?'action_evidence':'inspection_evidence',op.task_id,files=>db.outbox.update(op.id,{files}));
     const result=(await post('/tasks/'+op.task_id+(isAction?'/actions':'/inspections'),{...op.payload,evidence_media_ids:ids},op.id)).data;
     op.result=result;await db.outbox.update(op.id,{result});emit();
    }
    if(op.closure)await post('/cases/'+op.result.case_id+'/closure-requests',{...op.closure,expected_version:op.result.case_version,evidence_media_ids:op.files.filter(f=>f.state==='ready').map(f=>f.media_id)},op.closure_id);
   }
   await db.transaction('rw',db.outbox,db.meta,async()=>{await db.outbox.delete(op.id);await putMeta('last-sync:'+owner,new Date().toISOString())});emit();
  }catch(err){
   const e=err as ApiError;
   if(e.status===401){await pauseForSignIn(owner,e.message);throw e}
   const permanent=[403,409,413,415,422].includes(e.status);
   await db.outbox.update(op.id,{state:permanent?'blocked':'queued',attempts:op.attempts+1,next_at:Date.now()+Math.min(300000,2000*2**Math.min(op.attempts,8)+Math.random()*1000),error:(op.result?'Result recorded; review request pending. ':'')+e.message});emit();
   if(e.status===403)break;
  }
 }
 await refreshOwn(u);
}
export async function syncAll(owner:string,manual=true){
 if(syncing){
  if(manual){queuedManualOwner=owner;await currentSync?.catch(()=>{})}
  return;
 }
 const run=async(targetOwner:string,isManual:boolean)=>{
  syncing=true;emit();
  try{
   // Web Locks serialize same-origin tabs; server idempotency remains authoritative after crashes.
   if(navigator.locks)await navigator.locks.request('shield-sync:'+targetOwner,{ifAvailable:!isManual},lock=>lock?sendQueued(targetOwner,isManual):undefined);
   else await sendQueued(targetOwner,isManual);
  }finally{syncing=false;emit()}
 };
 let err:unknown=null;
 const p=run(owner,manual).catch(e=>{err=e});
 currentSync=p;
 await p;
 while(queuedManualOwner){
  const nextOwner=queuedManualOwner;queuedManualOwner=null;err=null;
  const p2=run(nextOwner,true).catch(e=>{err=e});
  currentSync=p2;
  await p2;
 }
 currentSync=null;
 if(err)throw err;
}
export async function refreshOwn(u:User){
 let cursor:string|null=null;
 for(let page=0;page<5;page++){
  const data:any=await api('/reports?mine=true'+(cursor?'&cursor='+cursor:''));
  await db.transaction('rw',db.drafts,async()=>{for(const server of data.data){
   const old=await db.drafts.get(server.client_report_id);
   if(old&&old.owner!==u.id)throw new ApiError(409,'A local receipt ID belongs to another author. Its records have been retained.');
   await db.drafts.put(old?{...old,server,state:'received',receipt:old.receipt||{report_id:server.id,case_id:server.case_id,received_at:server.received_at}}:{id:server.client_report_id,owner:u.id,site_id:server.site_id,category:server.category,landmark_text:server.landmark_text,observed_at:server.observed_at,description:server.description,files:[],state:'received',created_at:server.received_at,server,receipt:{report_id:server.id,case_id:server.case_id,received_at:server.received_at}});
  }})
  cursor=data.next_cursor;if(!cursor)break;
 }
 emit();
}
export async function replacePhotos(draft:Draft,files:LocalFile[]){
 await db.transaction('rw',db.drafts,db.outbox,async()=>{
  const current=await db.drafts.get(draft.id);
  if(!current||current.owner!==draft.owner||!current.receipt)throw new Error(t('error.owner'));
  const photos=[...current.files.filter(f=>f.state==='ready'),...files];validatePhotos(photos);
  await db.drafts.update(current.id,{files:photos});
  const op=await db.outbox.get(current.id);
  if(op)await db.outbox.update(op.id,{state:'queued',next_at:0,error:undefined});
  else await db.outbox.put({id:current.id,owner:current.owner,aggregate:current.id,kind:'report',payload:{},files:[],state:'queued',attempts:0,next_at:0,created_at:current.created_at});
 });
}
