import {VOICE_LANGS,type VoiceLang} from './i18n';
import {getCachedAudio,putCachedAudio} from './offline';

export type VoiceSource='static'|'cache'|'server'|'speech';
export type PlaybackState={
 activeKey:string|null;
 status:'idle'|'loading'|'playing'|'error';
 source?:VoiceSource;
 message?:string;
};

export const audioEvents=new EventTarget();

let state:PlaybackState={activeKey:null,status:'idle'};
let currentAudio:HTMLAudioElement|null=null;
let currentUrl:string|null=null;
let playSeq=0;

function setState(next:PlaybackState){
 state=next;
 audioEvents.dispatchEvent(new Event('change'));
}

export function getPlaybackState():PlaybackState{
 return state;
}

function cleanupElement(){
 if(currentAudio){
  currentAudio.onended=null;
  currentAudio.onerror=null;
  try{currentAudio.pause()}catch{}
  currentAudio=null;
 }
 if(currentUrl){
  URL.revokeObjectURL(currentUrl);
  currentUrl=null;
 }
}

export function stopVoice(){
 playSeq++;
 cleanupElement();
 try{
  if(typeof window!=='undefined'&&'speechSynthesis'in window)window.speechSynthesis.cancel();
 }catch{}
 setState({activeKey:null,status:'idle'});
}

async function playBlob(key:string,blob:Blob,source:VoiceSource,seq:number):Promise<boolean>{
 if(seq!==playSeq)return false;
 cleanupElement();
 const url=URL.createObjectURL(blob);
 const audio=new Audio(url);
 currentUrl=url;
 currentAudio=audio;
 audio.onended=()=>{
  if(seq!==playSeq)return;
  cleanupElement();
  setState({activeKey:null,status:'idle'});
 };
 audio.onerror=()=>{
  if(seq!==playSeq)return;
  cleanupElement();
  setState({activeKey:key,status:'error',message:'Audio playback failed on this device.'});
 };
 try{
  await audio.play();
  if(seq!==playSeq){cleanupElement();return false}
  setState({activeKey:key,status:'playing',source});
  return true;
 }catch{
  cleanupElement();
  return false;
 }
}

function speakFallback(key:string,text:string,lang:VoiceLang,seq:number):boolean{
 if(seq!==playSeq)return false;
 if(typeof window==='undefined'||!('speechSynthesis'in window)||typeof SpeechSynthesisUtterance==='undefined')return false;
 try{
  window.speechSynthesis.cancel();
  const utter=new SpeechSynthesisUtterance(text);
  const meta=VOICE_LANGS.find(v=>v.code===lang);
  utter.lang=meta?.bcp47||'en-IN';
  utter.onend=()=>{if(seq===playSeq)setState({activeKey:null,status:'idle'})};
  utter.onerror=()=>{if(seq===playSeq)setState({activeKey:key,status:'error',message:'Device voice synthesis could not play.'})};
  setState({activeKey:key,status:'playing',source:'speech'});
  window.speechSynthesis.speak(utter);
  return true;
 }catch{
  return false;
 }
}

export interface PlayVoiceOptions{
 key:string;
 lang:VoiceLang;
 owner?:string;
 kind?:'task'|'report'|'case'|'static';
 resourceId?:string;
 staticKey?:string;
 apiPath?:string;
 fallbackText:string;
 voiceEnabled?:boolean;
}

export async function playVoice(opts:PlayVoiceOptions){
 if(state.activeKey===opts.key&&(state.status==='playing'||state.status==='loading')){
  stopVoice();
  return;
 }
 stopVoice();
 const seq=playSeq;
 setState({activeKey:opts.key,status:'loading'});

 // 1. Pre-baked static guidance pack (SW cached for offline field use)
 if(opts.staticKey){
  try{
   const res=await fetch('/audio/'+opts.lang+'/'+opts.staticKey+'.ogg');
   const ct=res.headers.get('content-type')||'';
   if(res.ok&&ct.startsWith('audio/')){
    const blob=await res.blob();
    if(blob.size>0&&await playBlob(opts.key,blob,'static',seq))return;
   }
  }catch{}
  if(seq!==playSeq)return;
 }

 // 2. IndexedDB owner-scoped audio cache
 const kind=opts.kind||'static';
 const resourceId=opts.resourceId||opts.key;
 const cacheId=opts.owner?`${opts.owner}:${kind}:${resourceId}:${opts.lang}`:'';
 if(cacheId&&opts.owner){
  const cached=await getCachedAudio(cacheId,opts.owner);
  if(cached&&await playBlob(opts.key,cached.blob,'cache',seq))return;
  if(seq!==playSeq)return;
 }

 // 3. Server OmniVoice endpoint
 if(opts.apiPath&&opts.voiceEnabled!==false&&navigator.onLine){
  try{
   const sep=opts.apiPath.includes('?')?'&':'?';
   const res=await fetch('/api/v1'+opts.apiPath+sep+'lang='+opts.lang,{credentials:'same-origin'});
   const ct=res.headers.get('content-type')||'';
   if(res.ok&&ct.startsWith('audio/')){
    const blob=await res.blob();
    if(blob.size>0){
     if(cacheId&&opts.owner){
      void putCachedAudio({
       id:cacheId,
       owner:opts.owner,
       lang:opts.lang,
       kind,
       resource_id:resourceId,
       blob,
       mime:ct,
       engine:res.headers.get('x-voice-engine')||'omnivoice',
       created_at:new Date().toISOString(),
      });
     }
     if(await playBlob(opts.key,blob,'server',seq))return;
    }
   }
  }catch{}
  if(seq!==playSeq)return;
 }

 // 4. Browser speechSynthesis fallback
 if(speakFallback(opts.key,opts.fallbackText,opts.lang,seq))return;
 if(seq===playSeq)setState({activeKey:opts.key,status:'error',message:'Voice readout is unavailable offline or without a browser speech engine.'});
}
