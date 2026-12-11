import {api} from './api';
import {type VoiceLang} from './i18n';

export type SttLang=VoiceLang|'auto';

export type SttWord={
 word:string;
 start_s:number;
 end_s:number;
 confidence:number;
};

export type SttSegment={
 text:string;
 start_s:number;
 end_s:number;
 confidence:number;
 language:string;
};

export type SttResult={
 text:string;
 language:string;
 duration_s:number;
 confidence:number;
 words:SttWord[];
 segments:SttSegment[];
 engine:string;
 language_probs?:Record<string,number>;
};

export type SttStatus={
 enabled:boolean;
 engine:string;
 model_path:string;
 checkpoint_exists:boolean;
 device:string|null;
 loaded:boolean;
 languages:string[];
 streaming_supported:boolean;
 supported_formats:string[];
 reason?:string;
};

export async function getSttStatus():Promise<SttStatus>{
 const r=await api<{data:SttStatus}>('/stt/status');
 return r.data;
}

function downsampleTo16k(input:Float32Array,srcRate:number):Int16Array<ArrayBuffer>{
 if(srcRate<=0||input.length===0)return new Int16Array(new ArrayBuffer(0));
 const dstRate=16000;
 if(srcRate===dstRate){
  const out=new Int16Array(new ArrayBuffer(input.length*2));
  for(let i=0;i<input.length;i++){
   const s=Math.max(-1,Math.min(1,input[i]));
   out[i]=s<0?s*32768:s*32767;
  }
  return out;
 }
 const ratio=srcRate/dstRate;
 const dstLen=Math.max(1,Math.round(input.length/ratio));
 const out=new Int16Array(new ArrayBuffer(dstLen*2));
 for(let i=0;i<dstLen;i++){
  const pos=i*ratio;
  const lo=Math.floor(pos);
  const hi=Math.min(lo+1,input.length-1);
  const frac=pos-lo;
  const s=Math.max(-1,Math.min(1,input[lo]*(1-frac)+input[hi]*frac));
  out[i]=s<0?s*32768:s*32767;
 }
 return out;
}

function encodeWav16k(pcm:Int16Array):Blob{
 const dataBytes=pcm.length*2;
 const buf=new ArrayBuffer(44+dataBytes);
 const view=new DataView(buf);
 const writeStr=(off:number,s:string)=>{for(let i=0;i<s.length;i++)view.setUint8(off+i,s.charCodeAt(i))};
 writeStr(0,'RIFF');
 view.setUint32(4,36+dataBytes,true);
 writeStr(8,'WAVE');
 writeStr(12,'fmt ');
 view.setUint32(16,16,true);
 view.setUint16(20,1,true);
 view.setUint16(22,1,true);
 view.setUint32(24,16000,true);
 view.setUint32(28,32000,true);
 view.setUint16(32,2,true);
 view.setUint16(34,16,true);
 writeStr(36,'data');
 view.setUint32(40,dataBytes,true);
 new Int16Array(buf,44).set(pcm);
 return new Blob([buf],{type:'audio/wav'});
}

export async function convertAudioBlobToWav16k(blob:Blob):Promise<Blob>{
 const AudioCtx=window.AudioContext||(window as unknown as {webkitAudioContext:typeof AudioContext}).webkitAudioContext;
 if(!AudioCtx)throw new Error('Browser audio decoding is unavailable.');
 const ctx=new AudioCtx();
 try{
  const arr=await blob.arrayBuffer();
  const decoded=await ctx.decodeAudioData(arr.slice(0));
  const len=decoded.length;
  const mono=new Float32Array(len);
  const channels=decoded.numberOfChannels;
  for(let ch=0;ch<channels;ch++){
   const data=decoded.getChannelData(ch);
   for(let i=0;i<len;i++)mono[i]+=data[i]/channels;
  }
  const pcm=downsampleTo16k(mono,decoded.sampleRate);
  return encodeWav16k(pcm);
 }finally{
  await ctx.close().catch(()=>{});
 }
}

export async function transcribeAudioFile(
 file:Blob,
 lang:SttLang,
 filename='recording.wav',
 signal?:AbortSignal,
):Promise<SttResult>{
 const send=async(payload:Blob,name:string)=>{
  const form=new FormData();
  form.append('file',payload,name);
  form.append('lang',lang);
  const r=await api<{data:SttResult}>('/stt/transcribe',{method:'POST',body:form,signal});
  return r.data;
 };
 try{
  return await send(file,filename);
 }catch(err:unknown){
  const status=(err as {status?:number})?.status;
  // If server lacks ffmpeg/soundfile for compressed MP3/WebM/OGG, decode in browser to 16kHz PCM WAV and retry.
  if(status===422&&typeof AudioContext!=='undefined'){
   const wav=await convertAudioBlobToWav16k(file);
   return await send(wav,filename.replace(/\.[^.]+$/,'')+'.wav');
  }
  throw err;
 }
}

export type StreamCallbacks={
 onReady?:(info:{language:string;sample_rate:number})=>void;
 onPartial?:(res:SttResult)=>void;
 onFinal?:(res:SttResult)=>void;
 onError?:(message:string)=>void;
 onClose?:()=>void;
};

export class SpeechStreamClient{
 private ws:WebSocket|null=null;
 private stream:MediaStream|null=null;
 private ctx:AudioContext|null=null;
 private processor:ScriptProcessorNode|null=null;
 private source:MediaStreamAudioSourceNode|null=null;
 private closed=false;

 async start(lang:SttLang,cb:StreamCallbacks){
  if(!navigator.mediaDevices?.getUserMedia){
   throw new Error('Microphone capture is not supported in this browser.');
  }
  this.stream=await navigator.mediaDevices.getUserMedia({
   audio:{channelCount:1,echoCancellation:true,noiseSuppression:true},
  });
  const proto=location.protocol==='https:'?'wss:':'ws:';
  const url=`${proto}//${location.host}/api/v1/stt/stream?lang=${encodeURIComponent(lang)}`;
  const ws=new WebSocket(url);
  ws.binaryType='arraybuffer';
  this.ws=ws;

  await new Promise<void>((resolve,reject)=>{
   let settled=false;
   ws.onmessage=ev=>{
    try{
     const msg=JSON.parse(String(ev.data));
     if(msg.type==='ready'){
      cb.onReady?.(msg);
      if(!settled){settled=true;resolve()}
     }else if(msg.type==='partial'){
      cb.onPartial?.(msg as SttResult);
     }else if(msg.type==='final'){
      cb.onFinal?.(msg as SttResult);
     }else if(msg.type==='error'){
      const detail=String(msg.detail||'Live transcription failed.');
      cb.onError?.(detail);
      if(!settled){settled=true;reject(new Error(detail))}
     }
    }catch{
     // Ignore malformed frame
    }
   };
   ws.onerror=()=>{
    const detail='Speech streaming connection failed.';
    cb.onError?.(detail);
    if(!settled){settled=true;reject(new Error(detail))}
   };
   ws.onclose=ev=>{
    if(!settled){
     settled=true;
     reject(new Error(ev.reason||'Speech streaming connection closed.'));
    }
    this.cleanupAudio();
    cb.onClose?.();
   };
  });

  if(this.closed)return;
  const AudioCtx=window.AudioContext||(window as unknown as {webkitAudioContext:typeof AudioContext}).webkitAudioContext;
  const ctx=new AudioCtx();
  this.ctx=ctx;
  const source=ctx.createMediaStreamSource(this.stream);
  this.source=source;
  const processor=ctx.createScriptProcessor(4096,1,1);
  this.processor=processor;
  processor.onaudioprocess=e=>{
   if(this.closed||!this.ws||this.ws.readyState!==WebSocket.OPEN)return;
   const ch0=e.inputBuffer.getChannelData(0);
   const pcm=downsampleTo16k(ch0,ctx.sampleRate);
   if(pcm.length>0)this.ws.send(pcm.buffer);
  };
  source.connect(processor);
  processor.connect(ctx.destination);
 }

 setLanguage(lang:SttLang){
  if(this.ws&&this.ws.readyState===WebSocket.OPEN){
   this.ws.send(JSON.stringify({type:'config',lang}));
  }
 }

 async stop(){
  this.closed=true;
  this.cleanupAudio();
  const ws=this.ws;
  this.ws=null;
  if(ws&&ws.readyState===WebSocket.OPEN){
   try{
    ws.send(JSON.stringify({type:'stop'}));
   }catch{}
   setTimeout(()=>{try{ws.close()}catch{}},300);
  }else if(ws){
   try{ws.close()}catch{}
  }
 }

 private cleanupAudio(){
  try{this.processor?.disconnect()}catch{}
  try{this.source?.disconnect()}catch{}
  this.processor=null;
  this.source=null;
  if(this.ctx){
   void this.ctx.close().catch(()=>{});
   this.ctx=null;
  }
  if(this.stream){
   for(const t of this.stream.getTracks())t.stop();
   this.stream=null;
  }
 }
}
