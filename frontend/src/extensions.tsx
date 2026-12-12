import {useEffect,useRef,useState,type FormEvent} from 'react';
import {api,post,type User} from './api';import {sitesFor} from './permissions';
import {Link} from './navigation';
const today=()=>new Date().toISOString().slice(0,10);
function ErrorNotice({error}:{error:string}){return error?<p className="notice error" role="alert">{error}</p>:null}
export function PublicExplanation(){return <div className="reading"><h1>Field evidence. Accountable response.</h1><p>SHIELD helps invited reporters record suspected dust observations and authorized teams track review, field work and independent disposition.</p><h2>Who uses it</h2><p>Reporters, inspectors, contractors and reviewers work within assigned sites.</p><h2>Report → review → action</h2><p>Save a safe observation, sync when connected, and follow its receipt. A human reviews it, assigns permitted field work and independently reviews the outcome.</p><h2>Limitations</h2><p>Synthetic demonstration with no live sponsor response. Photographs and report counts do not measure AQI or establish a legal violation. Closed does not mean the air is safe.</p><Link className="button" to="/login">Sign in</Link> <Link to="/help">Help</Link> · <Link to="/privacy">Privacy</Link></div>}
type PriorityInputs = {
  verified_distance_m?: number | null;
  sensitive_place_source?: string | null;
  corroboration?: number | null;
  corroboration_source?: string | null;
  override_band?: string | null;
};

export function Exports({user}:{user:User}){
  const sites=sitesFor(user,'export.create'),[site,setSite]=useState(sites[0]?.site_id||''),[from,setFrom]=useState(today()),[to,setTo]=useState(today()),[state,setState]=useState(''),[items,setItems]=useState<any[]>([]),[snapshot,setSnapshot]=useState<any>(null),[error,setError]=useState(''),[busy,setBusy]=useState(false),[tick,setTick]=useState(0);
  const activeSite=sites.some(s=>s.site_id===site)?site:(sites[0]?.site_id??'');
  const op=useRef<{body:string;key:string}|null>(null);
  const siteRef=useRef(activeSite);siteRef.current=activeSite;
  const mountedRef=useRef(true);
  const detailAbortRef=useRef<AbortController|null>(null);
  const opSeqRef=useRef(0);

  useEffect(()=>{mountedRef.current=true;return()=>{mountedRef.current=false;detailAbortRef.current?.abort()}},[]);

  useEffect(()=>{if(site!==activeSite)setSite(activeSite)},[site,activeSite]);

  useEffect(()=>{
    detailAbortRef.current?.abort();
    detailAbortRef.current=null;
    op.current=null;
    opSeqRef.current+=1;
    setBusy(false);
    setItems([]);
    setSnapshot(null);
    setError('');
  },[activeSite]);

  useEffect(()=>{
    if(!activeSite)return;
    const abort=new AbortController();
    void api('/exports?site_id='+activeSite,{signal:abort.signal})
      .then(r=>{if(!abort.signal.aborted)setItems(r.data)})
      .catch(e=>{if(!abort.signal.aborted)setError(e.message)});
    return()=>abort.abort();
  },[activeSite,tick]);

  function startDetailRequest(){
    detailAbortRef.current?.abort();
    const controller=new AbortController();
    detailAbortRef.current=controller;
    return controller;
  }

  async function create(e:FormEvent){
    e.preventDefault();
    const targetSite=activeSite;
    if(!targetSite)return;
    const opSeq=++opSeqRef.current;
    const controller=startDetailRequest();
    setBusy(true);setError('');
    const body={site_id:targetSite,received_from:from,received_to:to,states:state?[state]:[],format:'csv'},serialized=JSON.stringify(body);
    if(op.current?.body!==serialized)op.current={body:serialized,key:crypto.randomUUID()};
    try{
      const r=await post('/exports',body,op.current.key);
      if(controller.signal.aborted||siteRef.current!==targetSite||!mountedRef.current)return;
      op.current=null;
      setTick(x=>x+1);
      const detail=(await api('/exports/'+r.data.id,{signal:controller.signal})).data;
      if(!controller.signal.aborted&&siteRef.current===targetSite&&mountedRef.current){
        setSnapshot(detail);
      }
    }catch(err){
      if(!controller.signal.aborted&&siteRef.current===targetSite&&mountedRef.current){
        setError((err as Error).message);
      }
    }finally{
      if(mountedRef.current&&opSeqRef.current===opSeq)setBusy(false);
    }
  }

  async function download(id:string){
    const targetSite=activeSite;
    if(!targetSite)return;
    const opSeq=++opSeqRef.current;
    const controller=startDetailRequest();
    setBusy(true);setError('');
    try{
      const r=(await api('/exports/'+id,{signal:controller.signal})).data;
      if(controller.signal.aborted||siteRef.current!==targetSite||!mountedRef.current)return;
      setSnapshot(r);
      const url=URL.createObjectURL(new Blob(['\ufeff',r.content],{type:'text/csv;charset=utf-8'}));
      const a=document.createElement('a');a.href=url;a.download='shield-evidence-'+id+'.csv';a.click();
      setTimeout(()=>URL.revokeObjectURL(url),1000);
    }catch(err){
      if(!controller.signal.aborted&&siteRef.current===targetSite&&mountedRef.current){
        setError((err as Error).message);
      }
    }finally{
      if(mountedRef.current&&opSeqRef.current===opSeq)setBusy(false);
    }
  }

  async function printSummary(){
    if(!snapshot||!activeSite)return;
    const targetSite=activeSite;
    const snapshotId=snapshot.id;
    const controller=startDetailRequest();
    setError('');
    try{
      const fresh=(await api('/exports/'+snapshotId,{signal:controller.signal})).data;
      if(controller.signal.aborted||siteRef.current!==targetSite||!mountedRef.current)return;
      setSnapshot(fresh);
      requestAnimationFrame(()=>requestAnimationFrame(()=>window.print()));
    }catch(err){
      if(!controller.signal.aborted&&siteRef.current===targetSite&&mountedRef.current){
        setSnapshot(null);
        setError((err as Error).message);
      }
    }
  }

  return <><h1>Private evidence exports</h1><p>Separate site grant required. Your snapshots expire after 15 minutes; each download checks your current access. Reporter identity fields are excluded. Files already downloaded follow your organization's device policy.</p><ErrorNotice error={error}/><form className="panel access-form" onSubmit={create}><label>Export site<select value={activeSite} onChange={e=>setSite(e.target.value)}>{sites.map(s=><option key={s.site_id} value={s.site_id}>{s.site_name}</option>)}</select></label><label>Received from<input type="date" required value={from} onChange={e=>setFrom(e.target.value)}/></label><label>Received to<input type="date" required value={to} onChange={e=>setTo(e.target.value)}/></label><label>Case state<select value={state} onChange={e=>setState(e.target.value)}><option value="">All permitted states</option>{['received','under_review','assigned','inspected','mitigation_pending','closure_review','closed','unsupported'].map(s=><option key={s}>{s}</option>)}</select></label><button className="button" disabled={busy||!activeSite||!navigator.onLine}>Generate private export</button></form><h2>My export history</h2>{items.length===0&&<p>No exports at this site.</p>}{items.map(x=><article className="panel" key={x.id}><p>{x.created_at} · {x.state} · expires {x.expires_at}</p><button className="button secondary" disabled={busy||x.state!=='ready'} onClick={()=>void download(x.id)}>Download CSV {x.id.slice(0,8)}</button></article>)}{snapshot&&<section className="export-summary panel"><h2>Evidence summary</h2><p>Snapshot {snapshot.id} · generated {snapshot.created_at}</p><p>{snapshot.limitations}</p><button className="button no-print" onClick={()=>void printSummary()}>Print case summary</button>{snapshot.cases.length===0&&<p>No matching cases.</p>}{snapshot.cases.map((c:any)=><article key={c.case_id}><h3>Case {c.case_id}</h3><p>{c.status} · {c.category} · {c.landmark_text}</p><p>Observed {c.observed_at}; received {c.received_at}</p><p>{c.description}</p><p>Outcome: {c.disposition||'Not recorded'}</p><h4>Timeline</h4><ol>{c.timeline.map((x:any)=><li key={x.version}>{x.occurred_at} · {x.event_type} · revision {x.version}</li>)}</ol><h4>Recorded field work</h4>{c.results.map((r:any,i:number)=><p key={i}>{r.kind} · {r.finding||r.action_type} · {r.visited_at||r.occurred_at||r.created_at} · {r.note}</p>)}</article>)}</section>}</>;
}
export function ObservationMap({user}:{user:User}){
  const sites=sitesFor(user,'case.review').filter(s=>s.features?.observation_map),[site,setSite]=useState(sites[0]?.site_id||''),[from,setFrom]=useState(today()),[to,setTo]=useState(today()),[data,setData]=useState<any>(null),[error,setError]=useState(''),[tick,setTick]=useState(0);
  const activeSite=sites.some(s=>s.site_id===site)?site:(sites[0]?.site_id??'');
  useEffect(()=>{if(site!==activeSite)setSite(activeSite)},[site,activeSite]);
  useEffect(()=>{setData(null);setError('');if(!activeSite)return;const controller=new AbortController();void api('/sites/'+activeSite+'/map?'+new URLSearchParams({received_from:from,received_to:to}),{signal:controller.signal}).then(r=>{if(!controller.signal.aborted)setData(r.data)}).catch(e=>{if(!controller.signal.aborted)setError(e.message)});return()=>controller.abort()},[activeSite,from,to,tick]);
  const points=data?.points||[],xs=points.map((p:any)=>Number(p.longitude)),ys=points.map((p:any)=>Number(p.latitude)),minX=Math.min(...xs),minY=Math.min(...ys),dx=Math.max(.02,Math.max(...xs)-minX),dy=Math.max(.02,Math.max(...ys)-minY);
  return <><h1>Observation map</h1><p>Reported observations; not a measured pollution surface</p><div className="panel access-form"><label>Map site<select value={activeSite} onChange={e=>setSite(e.target.value)}>{sites.map(s=><option value={s.site_id} key={s.site_id}>{s.site_name}</option>)}</select></label><label>Map received from<input type="date" value={from} onChange={e=>setFrom(e.target.value)}/></label><label>Map received to<input type="date" value={to} onChange={e=>setTo(e.target.value)}/></label><button className="button secondary" disabled={!activeSite} onClick={()=>setTick(x=>x+1)}>Refresh map</button></div><ErrorNotice error={error}/>{data&&<><p>Last refreshed {data.as_of}. {data.location_notice}</p>{!points.length?<p>No reports in this view.</p>:<><svg className="observation-map" viewBox="0 0 640 360" role="img" aria-label="Approximate longitude and latitude observation map"><rect x="1" y="1" width="638" height="358" fill="#F4F7F8" stroke="#52616B"/><text x="20" y="22">North ↑ · approximate geographic view</text>{points.map((p:any,i:number)=><Link to={'/console/cases/'+p.id} key={p.id}><circle cx={40+(Number(p.longitude)-minX)/dx*540} cy={310-(Number(p.latitude)-minY)/dy*260} r="12" fill="#006B64"/><text x={40+(Number(p.longitude)-minX)/dx*540} y={310-(Number(p.latitude)-minY)/dy*260} textAnchor="middle" fill="white" fontSize="12">{i+1}</text><title>Observation {i+1}; uncertainty at least {p.uncertainty_m} meters</title></Link>)}</svg><ol>{points.map((p:any)=><li key={p.id}><Link to={'/console/cases/'+p.id}>{p.landmark_text||'Reported location'} · {p.status}</Link> · {p.observed_at} · rounded {p.latitude}, {p.longitude} · uncertainty ≥ {p.uncertainty_m}m</li>)}</ol></>}</>}</>;
}
export function ReviewExtensions({user,caseData,onChanged}:{user:User;caseData:any;onChanged:()=>void}){
  const features=user.memberships.find(m=>m.site_id===caseData.site_id&&m.features)?.features||{};
  const [priority,setPriority]=useState<any>(null);
  const [related,setRelated]=useState<any>(null);
  const [visual,setVisual]=useState<any>(null);
  const [error,setError]=useState('');
  const [busy,setBusy]=useState(false);
  const [priorityReason,setPriorityReason]=useState('');
  const [linkReason,setLinkReason]=useState('');
  const [distance,setDistance]=useState('');
  const [source,setSource]=useState('');
  const [corroboration,setCorroboration]=useState('');
  const [corroborationSource,setCorroborationSource]=useState('');
  const [override,setOverride]=useState('');
  const op=useRef<{body:string;key:string}|null>(null);
  const caseIdRef=useRef(caseData.id);caseIdRef.current=caseData.id;
  const mountedRef=useRef(true);
  const opSeqRef=useRef(0);

  useEffect(()=>{mountedRef.current=true;return()=>{mountedRef.current=false}},[]);

  function syncPriorityInputs(inputs?:PriorityInputs|null){
    setDistance(inputs?.verified_distance_m!=null?String(inputs.verified_distance_m):'');
    setSource(inputs?.sensitive_place_source??'');
    setCorroboration(inputs?.corroboration!=null?String(inputs.corroboration):'');
    setCorroborationSource(inputs?.corroboration_source??'');
    setOverride(inputs?.override_band??'');
  }

  useEffect(()=>{
    op.current=null;
    opSeqRef.current+=1;
    setBusy(false);
    setPriority(null);
    setRelated(null);
    setVisual(null);
    setError('');
    setPriorityReason('');
    setLinkReason('');
    syncPriorityInputs(null);
  },[caseData.id]);

  useEffect(()=>{
    const controller=new AbortController();
    const targetCaseId=caseData.id;
    async function load(){
      const tasks:Promise<void>[]=[];
      if(features.priority_rules){
        tasks.push((async()=>{
          try{
            const r=await api('/cases/'+targetCaseId+'/priority',{signal:controller.signal});
            if(!controller.signal.aborted&&caseIdRef.current===targetCaseId&&mountedRef.current){
              setPriority(r.data);
              syncPriorityInputs(r.data?.history?.[0]?.inputs);
            }
          }catch(e){
            if(!controller.signal.aborted&&caseIdRef.current===targetCaseId&&mountedRef.current){
              setError((e as Error).message);
            }
          }
        })());
      }
      if(features.related_observations){
        tasks.push((async()=>{
          try{
            const r=await api('/cases/'+targetCaseId+'/related',{signal:controller.signal});
            if(!controller.signal.aborted&&caseIdRef.current===targetCaseId&&mountedRef.current)setRelated(r.data);
          }catch(e){
            if(!controller.signal.aborted&&caseIdRef.current===targetCaseId&&mountedRef.current)setError((e as Error).message);
          }
        })());
      }
      if(features.visual_cue_ai){
        tasks.push((async()=>{
          try{
            const r=await api('/cases/'+targetCaseId+'/visual-cues',{signal:controller.signal});
            if(!controller.signal.aborted&&caseIdRef.current===targetCaseId&&mountedRef.current)setVisual(r.data);
          }catch(e){
            if(!controller.signal.aborted&&caseIdRef.current===targetCaseId&&mountedRef.current)setError((e as Error).message);
          }
        })());
      }
      await Promise.all(tasks);
    }
    void load();
    return()=>controller.abort();
  },[caseData.id,caseData.version,features.priority_rules,features.related_observations,features.visual_cue_ai]);

  async function mutate(path:string,body:any){
    const targetCaseId=caseData.id;
    const opSeq=++opSeqRef.current;
    setBusy(true);setError('');
    const payload={...body,expected_version:caseData.version};
    const serialized=`${targetCaseId}:${path}:${JSON.stringify(payload)}`;
    if(op.current?.body!==serialized)op.current={body:serialized,key:crypto.randomUUID()};
    try{
      await post('/cases/'+targetCaseId+'/'+path,payload,op.current.key);
      if(caseIdRef.current!==targetCaseId||!mountedRef.current)return;
      op.current=null;if(path==='priority')setPriorityReason('');else if(path==='related')setLinkReason('');onChanged();
    }catch(e){
      if(caseIdRef.current===targetCaseId&&mountedRef.current)setError((e as Error).message);
    }finally{
      if(mountedRef.current&&opSeqRef.current===opSeq)setBusy(false);
    }
  }

  if(!Object.values(features).some(Boolean))return null;
  return <section className="panel"><h2>Optional review context</h2><ErrorNotice error={error}/>{features.priority_rules&&<><h3>Inspection priority</h3>{priority&&<><p>{priority.override_band?'Reviewer override: '+priority.override_band:priority.band} · {priority.score??`${priority.lower}–${priority.upper}`} · {priority.rule_version} · calculated {priority.as_of}</p><p>{priority.limitations}</p><dl>{Object.entries(priority.components).map(([k,v])=><div key={k}><dt>{k}</dt><dd>{v===null?'Unknown':String(v)}</dd></div>)}</dl><details><summary>Review priority context and override</summary><form className="access-form" onSubmit={e=>{e.preventDefault();void mutate('priority',{verified_distance_m:distance!==''?Number(distance):null,sensitive_place_source:source,corroboration:corroboration!==''?Number(corroboration):null,corroboration_source:corroborationSource,override_band:override||null,reason:priorityReason})}}><label>Verified sensitive-place distance in meters<input type="number" min="0" max="1000000" value={distance} onChange={e=>setDistance(e.target.value)}/></label><label>Sensitive-place source and verification<input value={source} maxLength={500} onChange={e=>setSource(e.target.value)} required={distance!==''}/></label><label>Corroboration<select value={corroboration} onChange={e=>setCorroboration(e.target.value)}><option value="">Unknown</option><option value="0">Reviewed: none</option><option value="0.5">Independent corroboration</option><option value="1">Field observation</option></select></label><label>Corroboration source<input value={corroborationSource} maxLength={500} required={corroboration!==''} onChange={e=>setCorroborationSource(e.target.value)}/></label><label>Priority override<select value={override} onChange={e=>setOverride(e.target.value)}><option value="">Use calculated band</option><option value="inspect_first">Inspect first</option><option value="routine">Routine</option><option value="lower">Lower</option></select></label><label>Priority reason<textarea value={priorityReason} required onChange={e=>setPriorityReason(e.target.value)}/></label><button className="button" disabled={busy||!navigator.onLine}>Record priority review</button></form><h4>Context history</h4>{priority.history.map((h:any)=><p key={h.id}>{h.created_at} · {h.reason} · {JSON.stringify(h.inputs)}</p>)}</details></>}</>}{features.related_observations&&<><h3>Related observations</h3>{related&&<><p>{related.limitations}</p><label>Link reason<input value={linkReason} maxLength={2000} onChange={e=>setLinkReason(e.target.value)}/></label>{!related.candidates.length&&<p>No direct located candidates in this window.</p>}{related.candidates.map((x:any)=><article key={x.id}><Link to={'/console/cases/'+x.id}>{x.landmark_text||x.id.slice(0,8)}</Link><p>{x.distance_m}m{x.accuracy_m!=null?` · ±${Math.round(x.accuracy_m)}m`:''} · {x.observed_at} · {x.byte_reuse?'Exact byte reuse; independence not established':'No matched byte hash'}</p><button className="button secondary" disabled={busy||!linkReason.trim()||!navigator.onLine||related.links.some((l:any)=>l.related_case_id===x.id||l.case_id===x.id)} onClick={()=>void mutate('related',{related_case_id:x.id,reason:linkReason})}>Link observation {x.id.slice(0,8)}</button></article>)}<h4>Direct link history</h4>{related.links.map((l:any,i:number)=><p key={i}>{l.created_at} · {l.reason} · <Link to={'/console/cases/'+(l.case_id===caseData.id?l.related_case_id:l.case_id)}>Open linked case</Link></p>)}</>}</>}{features.visual_cue_ai&&<details><summary>Visual-cue assistance</summary><p>{visual?.state||'Loading'} · {visual?.reason}</p><p>{visual?.limitations}</p></details>}</section>;
}
