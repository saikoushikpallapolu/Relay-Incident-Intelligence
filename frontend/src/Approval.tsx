import {useEffect, useRef, useState} from 'react'
import Compare from './Compare'
import './approval.css'

type Version = {plan_id:string;version:number;review_state:string;status:string}
type SafetyCheck = { verdict: string; code: string; explanation: string; evidence_ids: string[] }
type Safety = {
  verdict: string
  valid_until: string | null
  checks: Record<string, SafetyCheck>
  hazards: Record<string, {severity: string; likelihood: string; band: string; explanation: string}>
  impact: {observed_nodes: string[]; potential: {node_id: string; path: string[]; evidence_ids: string[]}[]; leads: unknown[]}
  challenge: {result: string; window: string; fixture: string} | null
  ranking_notes: string[]
}
type Candidate = {safety?: Safety|null;candidate_id:string;component:string;change:string;prerequisite:string;blockers:string[];evidence_ids:string[];impact:string;risk:string;rollback:string;validation:string;replay:null|{result:string;reason:string;candidate:Record<string,number>|null}}
type Decision = {decision_id?:string;action:string;comment?:string;revision_job_id?:string}
type Plan = Version & {package_sha256:string;decisions:Decision[]; package?:{
  summary:string;verified_by_server:boolean;constraints:string[];candidates:Candidate[];selected_candidate_id:string|null;gates:Record<string,string>;sequence:string[];evidence_requests:string[];trace:{node:string;reason:string;result:string;duration_ms:number}[];usage:{mode:string;total_model_calls:number}
}}
class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}
async function api<T>(url:string,body?:unknown):Promise<T>{
  const res=await fetch('/api/'+url,body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{})
  const data=await res.json()
  if(!res.ok) throw new ApiError(res.status, data.detail||'Review unavailable. Refresh the incident.')
  return data
}
const label=(s:string)=>s.replaceAll('_',' ')
export default function Approval({incident,jump}:{incident:string;jump:(id:string)=>void}){
  const route='runs/'+incident+'/plans'
  const [versions,setVersions]=useState<Version[]>([])
  const [plan,setPlan]=useState<Plan>()
  const [busy,setBusy]=useState(true)
  const [error,setError]=useState('')
  const [constraint,setConstraint]=useState('')
  const [note,setNote]=useState('')
  const [refresh,setRefresh]=useState(0)
  const [clock,setClock]=useState(Date.now)
  const inFlight=useRef(false)
  useEffect(()=>{
    const timer=window.setInterval(()=>setClock(Date.now()),1000)
    return ()=>window.clearInterval(timer)
  },[])
  useEffect(()=>{
    let active=true
    async function load(){
      const {versions:list}=await api<{versions:Version[]}>(route)
      const last=list.at(-1)
      const target=last??await api<Version>(route,{})
      const current=await api<Plan>('plans/'+target.plan_id)
      if(active){setVersions(last?list:[target]); setPlan(current)}
    }
    load().catch(e=>{if(active)setError(e.message)}).finally(()=>{if(active)setBusy(false)})
    return ()=>{active=false}
  },[route,refresh])
  async function act(fn:()=>Promise<void>){
    if(inFlight.current) return
    inFlight.current=true
    setBusy(true);setError('')
    try{await fn();setNote('');setConstraint('')}
    catch(e){
      if(e instanceof ApiError && e.status===409) setError('This package changed. Refresh to load the latest version.')
      else setError(e instanceof Error?e.message:'Review unavailable.')
    }
    finally{inFlight.current=false;setBusy(false)}
  }
  const retry=()=>{setBusy(true);setError('');setRefresh(v=>v+1)}
  if(!plan?.package)return <section className="card">{busy?'Checking proposal…':error||'Planning is still pending.'} {!busy&&<button className="outline" onClick={retry}>Refresh plan</button>}</section>
  const p=plan.package
  const path='plans/'+plan.plan_id
  const latest=versions.at(-1)?.plan_id===plan.plan_id
  const pending=latest&&plan.review_state==='pending_review'&&plan.status!=='closed'
  const selected = p.candidates.find(candidate => candidate.candidate_id === p.selected_candidate_id)
  const expired = !!selected?.safety?.valid_until && Date.parse(selected.safety.valid_until) <= clock
  const ready=plan.status==='ready'&&p.verified_by_server&&!expired
  const hasProposal=plan.status==='ready'&&!!p.selected_candidate_id
  const heading=plan.status==='closed'?'No change needed':plan.status==='blocked'?'Change withheld':ready?'Recommended change':'More evidence needed'
  const withheldItems=plan.status==='blocked'?Array.from(new Set(p.candidates.flatMap(c=>c.blockers))):plan.status==='needs_evidence'?p.evidence_requests:[]
  const revise=async()=>{
    await api(route,{parent_plan_id:plan.plan_id})
    retry()
  }
  const decide=(action:string)=>act(async()=>{
    await api(path+'/decisions',{action,version:plan.version,expected_sha256:plan.package_sha256,
      idempotency_key:crypto.randomUUID(),comment:note||null,
      constraints:action==='request_further_investigation'&&constraint?[constraint]:[]})
    setPlan(await api<Plan>(path))
    if(action==='request_further_investigation') await revise()
  })
  return <div className="reviewGrid">
    <section className="card">
      <div className="line"><span className="kicker">Remediation · Version {plan.version}</span>
        {hasProposal&&<span className="proposalBadge">PROPOSED, NOT APPLIED</span>}
        <select aria-label="Package version" disabled={busy} value={plan.plan_id} onChange={e=>{
          const id=e.target.value;void act(async()=>setPlan(await api<Plan>('plans/'+id)))
        }}>{versions.map(v=><option key={v.plan_id} value={v.plan_id}>Version {v.version} · {label(v.status)}</option>)}</select>
      </div>
      <h2>{heading}</h2>
      <p>{p.summary}</p>
      {p.constraints.length>0&&<p><b>Reviewer constraints</b> · {p.constraints.map(label).join(', ')}</p>}
      {[...p.sequence,...p.evidence_requests].map(x=><p key={x}>{x}</p>)}
      {selected&&<section className="selectedRecovery" aria-label="Selected candidate summary">
        <h3>Validation, rollback, risk and impact · {label(selected.candidate_id)}</h3>
        <p><b>Validation (success criteria)</b> · {selected.validation}</p>
        <p><b>Rollback</b> · {selected.rollback}</p>
        <p><b>Risk</b> · {selected.risk}</p>
        <p><b>Impact</b> · {selected.impact}</p>
      </section>}
      {(plan.status==='blocked'||plan.status==='needs_evidence')&&<section className="withheldPanel" aria-label="Why this is withheld / What would unblock this">
        <h3>Why this is withheld / What would unblock this</h3>
        {withheldItems.length>0?<ul>{withheldItems.map(item=><li key={item}>{item}</li>)}</ul>:<p>No additional details recorded.</p>}
      </section>}
      <Compare candidates={p.candidates} selectedId={p.selected_candidate_id} />
      {p.candidates.map(c=><article key={c.candidate_id} className={p.selected_candidate_id===c.candidate_id?'picked':''}>
        <strong>{c.component} · {label(c.candidate_id)}</strong>
        <p>{c.change}</p>
        <div className="actions">{c.evidence_ids.map(id=><button key={id} className="outline" onClick={()=>jump(id)}>{id}</button>)}</div>
        <p><b>Isolated replay</b> · {c.replay?c.replay.result+' — '+c.replay.reason:'Unavailable'}</p>
        {c.safety?.checks.safety?.code==='INSUFFICIENT_WORKER_HEADROOM'&&
          <p className="hold"><b>Blocked by worker capacity.</b> {c.safety.checks.safety.explanation}</p>}
        {c.blockers.filter(blocker =>
          blocker !== c.replay?.reason &&
          !Object.values(c.safety?.checks ?? {}).some(check => blocker.startsWith(check.code+' · '))
        ).map((blocker,i)=><p key={`${blocker}-${i}`} className="hold">{blocker}</p>)}
        <details open={c===p.candidates[0]}><summary>Risk, impact and recovery</summary>
          {c.safety&&<>
            <h4>Change safety · {label(c.safety.verdict)}</h4>
            {c.safety.valid_until&&<p>Review evidence expires {new Date(c.safety.valid_until).toLocaleString()}</p>}
            {Object.entries(c.safety.checks).map(([gate,check])=><p key={gate}><b>{label(gate)} · {check.code==='SKIPPED_AFTER_REPLAY_FAILURE'?'Not run':label(check.verdict)}</b><br/>{check.explanation} ({check.code})</p>)}
            <p><b>Observed affected nodes</b> · {c.safety.impact.observed_nodes.join(', ')||'No measured impact'}</p>
            {c.safety.impact.potential.map(node=><p key={node.node_id}><b>Potential exposure</b> · {node.path.join(' → ')}{node.evidence_ids.map(id=><button key={id} className="outline" onClick={()=>jump(id)}>{id}</button>)}</p>)}
            {c.safety.impact.leads.length>0&&<p>{c.safety.impact.leads.length} unverified dependency leads</p>}
            {Object.entries(c.safety.hazards).map(([name,hazard])=><p key={name}><b>{label(name)} · {label(hazard.band)} risk</b> · {label(hazard.severity)} severity, {label(hazard.likelihood)} likelihood. {hazard.explanation}</p>)}
            <p><b>Alternate load</b> · {c.safety.challenge ? c.safety.challenge.result+' · '+c.safety.challenge.fixture+' · '+c.safety.challenge.window : 'Unavailable'}</p>
            {c.safety.ranking_notes.map(note=><p key={note}>{note}</p>)}
          </>}
          {(['prerequisite','risk','impact','validation','rollback'] as const).map(k=><p key={k}><b>{k[0].toUpperCase()+k.slice(1)}</b> · {c[k]}</p>)}
        </details>
      </article>)}
      <details><summary>Planning trace · {p.trace.length} steps</summary>
        <p>{label(p.usage.mode)} · {p.usage.total_model_calls} model calls including diagnosis</p>
        {p.trace.map((v,i)=><p key={i}><b>{label(v.node)}</b> · {v.result} · {v.duration_ms} ms<br/>{v.reason}</p>)}
      </details>
    </section>
    <section className="card">
      <span className="kicker">Human approval</span>
      <h2>{!latest?'Earlier version':pending?ready?'Awaiting decision':'Approval locked':plan.status==='closed'?'Closed':label(plan.review_state)}</h2>
      <p>Decisions are recorded in Relay. No change is applied.</p>
      {plan.review_state==='approved'&&<p className="approvedNote">Approved for operator review. No changes applied.</p>}
      {expired&&<p className="hold">Review evidence expired. Refresh the incident before approving.</p>}
      {Object.entries(p.gates).map(([gate,value])=><div className="line" key={gate}><span>{label(gate)}</span><b>{value}</b></div>)}
      {plan.decisions.map((d,i)=><p key={d.decision_id??`${d.action}-${i}`}><strong>{label(d.action)}</strong> {d.comment}</p>)}
      {pending&&<>
        <label>Review note<textarea maxLength={1000} value={note} onChange={e=>setNote(e.target.value)} placeholder="Optional · omit sensitive details"/></label>
        <label>Constraint for revision<select value={constraint} onChange={e=>setConstraint(e.target.value)}>
          <option value="">No additional constraint</option><option value="fixed_quota">Keep quota fixed</option>
          <option value="no_schema_change">No schema change</option><option value="no_downtime">No downtime</option>
        </select></label>
        <div className="actions">
          <button className="primary" disabled={busy||!ready||!!constraint} onClick={()=>decide('approve')}>Approve proposal</button>
          <button className="outline" disabled={busy||!!constraint} onClick={()=>decide('reject')}>Reject</button>
          <button className="outline" disabled={busy} onClick={()=>decide('request_further_investigation')}>Send back for revision</button>
        </div>
      </>}
      {latest&&plan.review_state==='revision_requested'&&<button className="outline" disabled={busy} onClick={()=>act(revise)}>Resume revision</button>}
      {error&&<p role="alert">{error} <button onClick={retry}>Refresh</button></p>}
      <h3>Approval package</h3>
      <div className="actions"><a href={'/api/'+path+'/export/json'}>Download JSON</a><a href={'/api/'+path+'/export/md'}>Download Markdown</a></div>
    </section>
  </div>
}
