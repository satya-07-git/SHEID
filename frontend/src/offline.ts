import Dexie,{type Table} from 'dexie';
import {api,post,getSession,ApiError,type User} from './api';
import {t} from './i18n';
import {can, sitesFor, mayRecordTask} from './permissions';
export type LocalFile={id:string;blob:Blob;name:string;mime:string;state?:string;media_id?:string;error?:string};
export type Draft={id:string;owner:string;site_id:string;category:string;config_revision?:number;category_options?:{code:string;label:string}[];observed_at:string;landmark_text:string;description:string;location?:{longitude:number;latitude:number;accuracy_m:number;source:string};files:LocalFile[];state:string;created_at:string;refreshed_at?:string;receipt?:any;server?:any};
export type Op={id:string;owner:string;kind:'report'|'result';aggregate:string;payload:any;files:LocalFile[];state:string;attempts:number;next_at:number;created_at:string;first_failed_at?:number;error?:string;last_status?:number;report_id?:string;task_id?:string;result?:any;closure?:any;closure_id?:string};
export const MAX_OUTBOX_ATTEMPTS=10;
export const MAX_OUTBOX_RETRY_MS=24*3600000;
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
 const site=sitesFor(u,'field.sync')[0]?.site_id;if(!site)return;
 await ensureOfflineShell();
 const config=(await api('/bootstrap?site_id='+site)).data;
 await putMeta('config:'+u.id,config);await putMeta('config:'+u.id+':'+site,config);
 if(can(u,'task.assigned')){const ts=(await api('/tasks?mine=true')).data;await db.transaction('rw',db.tasks,async()=>{await db.tasks.where('owner').equals(u.id).delete();await db.tasks.bulkPut(ts.map((t:any)=>({id:t.id,owner:u.id,data:t,refreshed_at:new Date().toISOString()})))})}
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
export function makeDraft(u:User):Draft{return {id:crypto.randomUUID(),owner:u.id,site_id:sitesFor(u,'report.create')[0]?.site_id||'',category:'dust_event',observed_at:new Date().toISOString(),landmark_text:'',description:'',files:[],state:'draft',created_at:new Date().toISOString()}}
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
function reportPayload(draft:Draft){return {client_report_id:draft.id,site_id:draft.site_id,category:draft.category,observed_at:draft.observed_at,location:draft.location||null,landmark_text:draft.landmark_text,description:draft.description,schema_version:1,privacy_notice_version:'demo-1',...(draft.config_revision?{config_revision:draft.config_revision}:{})}}
export async function queueReport(draft:Draft){
 if(!draft.landmark_text.trim()&&!usableLocation(draft.location))throw new Error(t('error.requiredLocation'));
 if(draft.location&&!usableLocation(draft.location))throw new Error(t('error.location'));
 if(draft.description.length>2000||draft.landmark_text.length>500||!/^[a-z][a-z0-9_]{0,63}$/.test(draft.category))throw new Error(t('error.fields'));
 const observed=Date.parse(draft.observed_at);if(!Number.isFinite(observed)||observed>Date.now()+86400000)throw new Error(t('error.time'));
 validatePhotos(draft.files);
 await db.transaction('rw',db.drafts,db.outbox,db.meta,async()=>{
  const old=await db.drafts.get(draft.id);const op=await db.outbox.get(draft.id);
  if(old&&(old.owner!==draft.owner||old.site_id!==draft.site_id))throw new Error(t('error.owner'));
  if(old&&old.state!=='draft')throw new Error(t('error.alreadySaved'));
  await db.drafts.put({...draft,state:old?.receipt?'received':'queued'});
  if(!op)await db.outbox.put({id:draft.id,owner:draft.owner,aggregate:draft.id,kind:'report',payload:reportPayload(draft),files:[],state:'queued',attempts:0,next_at:0,created_at:draft.created_at});
  else await db.outbox.update(op.id,{state:'queued',next_at:0,error:undefined,attempts:0,first_failed_at:undefined});
  await db.meta.delete('working:'+draft.owner);
 });
}
export async function queueResult(u:User,task:any,payload:any,files:LocalFile[],closure:any){
 if(!mayRecordTask(u,task))throw new ApiError(403,'This task kind is not assigned to your current site role.');
 const aggregate=task.id+':'+task.version;
 let id='';
 await db.transaction('rw',db.outbox,db.meta,async()=>{
  const old=await db.outbox.where('aggregate').equals(aggregate).first();if(old)throw new Error('This task version already has saved intent. Open Sync to inspect it before creating another command.');
  id=crypto.randomUUID();await db.outbox.put({id,owner:u.id,aggregate,kind:'result',payload,files,state:'queued',attempts:0,next_at:0,created_at:new Date().toISOString(),task_id:task.id,report_id:task.primary_report_id,closure,closure_id:crypto.randomUUID()});await db.meta.delete('taskwork:'+u.id+':'+task.id);
 });return id;
}
let activeSync:Promise<void>|null=null;
let activeEdit:Promise<unknown>|null=null;
export const syncEvents=new EventTarget();
const syncChannel=typeof BroadcastChannel!=='undefined'?new BroadcastChannel('shield-field-changes'):null;
if(syncChannel)syncChannel.onmessage=()=>syncEvents.dispatchEvent(new Event('change'));
const emit=()=>{syncEvents.dispatchEvent(new Event('change'));syncChannel?.postMessage('changed')};
export async function pauseForSignIn(owner:string,message:string){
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
  if(['rejected','expired'].includes(r.state)){f.error=r.state==='expired'?'Photo upload expired. Replace it; the saved report or task intent is retained.':'Photo rejected. Replace it; the report or task intent is retained.';await persist?.(files);throw new ApiError(422,f.error)}
  if(['reserved','uploading'].includes(r.state)){
   const chunkBytes=r.upload_chunk_bytes;
   if(Number.isInteger(chunkBytes)&&chunkBytes>0&&chunkBytes<=3*1024*1024&&f.blob.size>chunkBytes){
    for(let offset=0;offset<f.blob.size;offset+=chunkBytes){
     await api(r.upload_url+'&chunk_offset='+offset,{method:'PUT',body:f.blob.slice(offset,offset+chunkBytes,f.mime),headers:{'Content-Type':f.mime}});
    }
   }else await api(r.upload_url,{method:'PUT',body:f.blob,headers:{'Content-Type':f.mime}});
  }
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
 for(const snapshot of ops){
  const op=await db.outbox.get(snapshot.id);
  if(!op||op.owner!==owner||(!manual&&(op.state==='blocked'||op.state==='auth_required'||op.next_at>Date.now())))continue;
  const claimed=await db.outbox.where('id').equals(snapshot.id).filter(row=>row.owner===owner&&(manual||(row.state!=='blocked'&&row.state!=='auth_required'&&row.next_at<=Date.now()))).first();
  if(!claimed)continue;
  if(claimed.state!=='sending'){await db.outbox.update(claimed.id,{state:'sending',error:undefined});emit()}
  try{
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
    const server=(await api('/reports/'+draft.receipt.report_id)).data;await db.drafts.update(draft.id,{server,state:'received',refreshed_at:new Date().toISOString()});
   }else{
    if(!op.result){
     const isAction=op.payload.action_type!==undefined;
     const ids=await uploadFiles(op.files,op.report_id!,isAction?'action_evidence':'inspection_evidence',op.task_id,files=>db.outbox.update(op.id,{files}));
     const result=(await post('/tasks/'+op.task_id+(isAction?'/actions':'/inspections'),{...op.payload,evidence_media_ids:ids},op.id)).data;
     op.result=result;await db.outbox.update(op.id,{result});emit();
    }
    if(op.closure){
     if(!op.result?.case_id||op.result?.case_version===undefined)throw new TypeError('Saved task result is missing case metadata.');
     await post('/cases/'+op.result.case_id+'/closure-requests',{...op.closure,expected_version:op.result.case_version,evidence_media_ids:op.files.filter(f=>f.state==='ready').map(f=>f.media_id)},op.closure_id);
    }
   }
   await db.transaction('rw',db.outbox,db.meta,async()=>{await db.outbox.delete(op.id);await putMeta('last-sync:'+owner,new Date().toISOString())});
  }catch(err){
   const prefix=op.result?'Result recorded; review request pending. ':'';
   if(!(err instanceof ApiError)){
    const raw=err instanceof Error?(err.message||err.name):String(err||'Local sync error');
    await db.outbox.update(op.id,{state:'blocked',last_status:undefined,attempts:op.attempts+1,first_failed_at:op.first_failed_at??Date.now(),next_at:0,error:prefix+raw});emit();
    continue;
   }
   if(err.status===401){await pauseForSignIn(owner,err.message);throw err}
   const permanent=err.status>=400&&err.status<500&&err.status!==408&&err.status!==429;
   const now=Date.now();
   const firstFailedAt=op.first_failed_at??(op.attempts>0?Date.parse(op.created_at)||now:now);
   const nextAttempts=op.attempts+1;
   const retryExpired=!permanent&&(nextAttempts>=MAX_OUTBOX_ATTEMPTS||now-firstFailedAt>=MAX_OUTBOX_RETRY_MS);
   const blocked=permanent||retryExpired;
   const reason=retryExpired?(nextAttempts>=MAX_OUTBOX_ATTEMPTS?`Needs attention: automatic sync stopped after ${nextAttempts} failed attempts. `:'Needs attention: automatic sync timed out after 24 hours of failed retries. ')+err.message:err.message;
   await db.outbox.update(op.id,{state:blocked?'blocked':'queued',last_status:err.status,attempts:nextAttempts,first_failed_at:firstFailedAt,next_at:blocked?0:now+Math.min(300000,2000*2**Math.min(op.attempts,8)+Math.random()*1000),error:prefix+reason});emit();
   if(err.status===403)break;
  }
 }
 await refreshOwn(u);
}
export async function syncAll(owner:string,manual=true){
 while(activeEdit||activeSync){
  if(!manual)return;
  if(activeEdit)await activeEdit.catch(()=>{});
  if(activeSync)await activeSync.catch(()=>{});
 }
 const run=async()=>{
  // Manual intent waits for active tabs; automatic passes skip a busy lock.
  if(navigator.locks)await navigator.locks.request('shield-sync:'+owner,manual?{}:{ifAvailable:true},lock=>lock?sendQueued(owner,manual):undefined);
  else await sendQueued(owner,manual);
 };
 activeSync=run().finally(()=>{activeSync=null;if(manual)emit()});if(manual)emit();
 return activeSync;
}
export async function refreshOwn(u:User){
 let cursor:string|null=null;
 const seen=new Set<string>();
 while(true){
  const data:any=await api('/reports?mine=true'+(cursor?'&cursor='+encodeURIComponent(cursor):''));
  await db.transaction('rw',db.drafts,async()=>{for(const server of data.data){
   const old=await db.drafts.get(server.client_report_id);
   if(old&&old.owner!==u.id)throw new ApiError(409,'A local receipt ID belongs to another author. Its records have been retained.');
   await db.drafts.put(old?{...old,server,state:'received',refreshed_at:new Date().toISOString(),receipt:old.receipt||{report_id:server.id,case_id:server.case_id,received_at:server.received_at}}:{id:server.client_report_id,owner:u.id,site_id:server.site_id,category:server.category,landmark_text:server.landmark_text,observed_at:server.observed_at,description:server.description,files:[],state:'received',created_at:server.received_at,refreshed_at:new Date().toISOString(),server,receipt:{report_id:server.id,case_id:server.case_id,received_at:server.received_at}});
  }})
  const next=data.next_cursor;
  if(!next||seen.has(next))break;
  seen.add(next);
  cursor=next;
 }
 emit();
}
async function editMediaWhenIdle<T>(owner:string,edit:()=>Promise<T>):Promise<T>{
 while(activeSync||activeEdit){
  if(activeSync)await activeSync.catch(()=>{});
  if(activeEdit)await activeEdit.catch(()=>{});
 }
 const run=()=>navigator.locks?navigator.locks.request('shield-sync:'+owner,edit):edit();
 const pending=run();
 activeEdit=pending;
 try{return await pending}finally{if(activeEdit===pending)activeEdit=null}
}
export async function replacePhotos(draft:Draft,files:LocalFile[]){
 await editMediaWhenIdle(draft.owner,()=>db.transaction('rw',db.drafts,db.outbox,async()=>{
  const current=await db.drafts.get(draft.id);
  if(!current||current.owner!==draft.owner||!current.receipt)throw new Error(t('error.owner'));
  const photos=[...current.files.filter(f=>!['rejected','expired'].includes(f.state||'')),...files];validatePhotos(photos);
  await db.drafts.update(current.id,{files:photos});
  const op=await db.outbox.get(current.id);
  if(op)await db.outbox.update(op.id,{state:'queued',next_at:0,error:undefined,attempts:0,first_failed_at:undefined});
  else await db.outbox.put({id:current.id,owner:current.owner,aggregate:current.id,kind:'report',payload:{},files:[],state:'queued',attempts:0,next_at:0,created_at:current.created_at});
 }));emit();
}
export async function replaceResultPhotos(owner:string,id:string,files:LocalFile[]){
 await editMediaWhenIdle(owner,()=>db.transaction('rw',db.outbox,async()=>{
  const op=await db.outbox.get(id);
  if(!op||op.owner!==owner||op.kind!=='result'||op.result||op.state!=='blocked'||!op.files.some(f=>['rejected','expired'].includes(f.state||'')))throw new Error('Only rejected or expired proof awaiting its first accepted result can be replaced.');
  const photos=[...op.files.filter(f=>!['rejected','expired'].includes(f.state||'')),...files];validatePhotos(photos);
  if(!photos.length&&!op.closure?.exception_reason?.trim())throw new Error('Provide replacement proof or retain the saved exception reason.');
  await db.outbox.update(id,{files:photos,state:'queued',next_at:0,error:undefined,attempts:0,first_failed_at:undefined});
 }));emit();
}
export async function reconcileTaskIntent(owner:string,id:string){
 return editMediaWhenIdle(owner,async()=>{
 const saved=await db.outbox.get(id);
 if(!saved?.task_id||saved.owner!==owner)throw new Error('Open your own saved task intent.');
 const current=(await api('/tasks/'+saved.task_id)).data;
 if(!['assigned','rework','in_progress'].includes(current.status))throw new Error('The server may already have this result. Keep the saved command and ask the reviewer to resolve the current task before creating another result.');
 await db.transaction('rw',db.outbox,db.meta,async()=>{
  const op=await db.outbox.get(id);
  if(!op||op.owner!==owner||op.kind!=='result'||op.result||op.state!=='blocked'||![409,422].includes(op.last_status||0))throw new Error('Only unaccepted, blocked task intent can be deliberately reconciled.');
  const at=new Date(op.payload.visited_at||op.payload.occurred_at);
  const form={finding:op.payload.finding||'visible_dust_observed',note:op.payload.note,at:new Date(at.getTime()-at.getTimezoneOffset()*60000).toISOString().slice(0,16),exception:op.closure?.exception_reason||''};
  await putMeta('retired-op:'+owner+':'+op.id,{...op,retired_at:new Date().toISOString()});
  await putMeta('taskwork:'+owner+':'+op.task_id,{form,files:op.files,base_version:current.version,reconciled_from:op.id});
  await db.outbox.delete(op.id);
 });emit();return saved.task_id;
 });
}
export async function reconcileClosureRequest(
 owner:string,
 id:string,
 updates?:{note?:string;exception_reason?:string|null},
):Promise<{status:'requeued'|'retired';task_id:string;case_version?:number;case_status:string}>{
 return editMediaWhenIdle(owner,async()=>{
  const saved=await db.outbox.get(id);
  if(!saved||saved.owner!==owner||saved.kind!=='result'||!saved.result||!saved.closure||saved.state!=='blocked'){
   throw new Error('Only a blocked review request whose task result was already recorded can be reconciled here.');
  }
  if(!saved.task_id)throw new Error('Saved review request is missing its task reference.');
  const current=(await api('/tasks/'+saved.task_id)).data;
  await db.tasks.put({id:saved.task_id,owner,data:current,refreshed_at:new Date().toISOString()});
  const isAction=saved.payload?.action_type!==undefined;
  const awaitingClosure=current.status==='submitted'&&current.case_status===(isAction?'mitigation_pending':'inspected');
  if(!awaitingClosure){
   await db.transaction('rw',db.outbox,db.meta,async()=>{
    const op=await db.outbox.get(id);
    if(!op||op.owner!==owner||op.kind!=='result'||!op.result||op.state!=='blocked')throw new Error('Saved review request changed before reconciliation.');
    await putMeta('retired-op:'+owner+':'+op.id,{...op,retired_at:new Date().toISOString(),server_task:current});
    await db.outbox.delete(op.id);
   });
   emit();
   return {status:'retired',task_id:saved.task_id,case_status:current.case_status};
  }
  await db.transaction('rw',db.outbox,async()=>{
   const op=await db.outbox.get(id);
   if(!op||op.owner!==owner||op.kind!=='result'||!op.result||!op.closure||op.state!=='blocked')throw new Error('Saved review request changed before reconciliation.');
   const nextClosure={
    ...op.closure,
    ...(updates?.note!==undefined?{note:updates.note}:{}),
    ...(updates?.exception_reason!==undefined?{exception_reason:updates.exception_reason}:{}),
   };
   if(!String(nextClosure.note||'').trim())throw new Error('Enter a review request note.');
   await db.outbox.update(id,{
    result:{...op.result,case_version:current.case_version},
    closure:nextClosure,
    closure_id:crypto.randomUUID(),
    state:'queued',
    next_at:0,
    error:undefined,
    last_status:undefined,
    attempts:0,
    first_failed_at:undefined,
   });
  });
  emit();
  return {status:'requeued',task_id:saved.task_id,case_version:current.case_version,case_status:current.case_status};
 });
}
export async function discardBlockedClosure(owner:string,id:string){
 return editMediaWhenIdle(owner,async()=>{
  await db.transaction('rw',db.outbox,db.meta,async()=>{
   const op=await db.outbox.get(id);
   if(!op||op.owner!==owner||op.kind!=='result'||!op.result||op.state!=='blocked'){
    throw new Error('Only a blocked review request whose task result was already recorded can be dismissed.');
   }
   await putMeta('retired-op:'+owner+':'+op.id,{...op,retired_at:new Date().toISOString()});
   await db.outbox.delete(op.id);
  });
  emit();
 });
}
