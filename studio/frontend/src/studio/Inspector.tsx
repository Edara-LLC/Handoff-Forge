import { useState } from 'react'
import { ArrowRight, ArrowUpRight, Check, ChevronDown, CircleAlert, CircleCheck, Copy, Fingerprint, GitPullRequest, ShieldCheck } from 'lucide-react'
import { AgentIcon, identity } from './CommunicationGraph'
import { callFor, fraction, sources, type Agent, type Call, type CallInfo, type ConflictFact, type Edit, type Fact, type Observation, type Role, type Run } from './evidence'

export function Raw({label,value}:{label:string;value:string}){
  const [copied,setCopied]=useState(false)
  return <details className="raw">
    <summary>{label}<ChevronDown size={15}/></summary>
    <button className="link" onClick={async()=>{
      await navigator.clipboard.writeText(value)
      setCopied(true)
      setTimeout(()=>setCopied(false),1500)
    }}>{copied?<Check/>:<Copy/>} {copied?'Copied':'Copy exact text'}</button>
    <pre>{value}</pre>
  </details>
}
function Row({name,value}:{name:string;value:string|number|null}){
  return <div className="detail-row"><dt>{name}</dt><dd>{value??'Unavailable'}</dd></div>
}
export function Trace({call,run}:{call:CallInfo;run?:Run<Fact>}){
  const p=call.provider, f=call.forge
  return <div className="trace">
    {f?.trace_check.messages_usage_timestamps_and_ids_match && <><div className="verified"><ShieldCheck size={16}/>Authenticated readback on file</div>
      <a className="link" target="_blank" rel="noreferrer" href={f.url}>View in Agent Lens <ArrowUpRight/></a></>}
    <dl>
      <Row name="Provider" value={p.underlying_provider}/>
      <Row name="Gateway" value={p.api_gateway}/>
      <Row name="Route" value={p.route_requested}/>
      <Row name="Model" value={p.response_model}/>
      <Row name="Started" value={p.started_at}/>
      <Row name="Finished" value={p.ended_at}/>
      <Row name="Latency" value={p.seconds+' s'}/>
      <Row name="Tokens" value={call.token_usage.input_tokens+' in · '+call.token_usage.output_tokens+' out'}/>
      <Row name="Cost" value={p.actual_cost_usd==null?null:'$'+p.actual_cost_usd}/>
      <Row name="Attempt" value={call.attempt_id}/>
      <Row name="Response ID" value={p.response_id}/>
      {run && <><Row name="Protocol" value={run.protocol_fingerprint}/><Row name="Experiment" value={run.experiment_id}/><Row name="Run" value={run.run_id}/></>}
      <Row name="Source" value={call.source.path}/>
      <Row name="SHA-256" value={call.source.sha256}/>
      {f && <><Row name="Call ID" value={f.trace_check.call_id}/><Row name="Readback" value={f.readback_sha256}/></>}
    </dl>
  </div>
}
const fields=['claim','status','confidence','qualification'] as const
const display=(value:Observation[typeof fields[number]])=>value===null?<code>null</code>:value
function EvidenceRecord({run,role,id,change}:{run:Run;role:Role;id:string;change:(id:string)=>void}){
  const records=sources(run,role)
  const input=records.find(f=>f.id===id)!
  const output=callFor(run,role).parsed_response.facts.find(f=>f.id===id)
  const coord=role==='coordinator'
  const issue=run.discrepancies[role]?.find(d=>d.source_id===id)
  const owner=coord?Object.entries(callFor(run,'coordinator').payload.reports!).find(([,report])=>report.facts.some(r=>r.id===id))?.[0] as Role:role
  const upstream=coord&&run.discrepancies[owner]?.some(d=>d.source_id===id)
  const changed=fields.filter(field=>input[field]!==output?.[field])
  return <>
    <div className="record-title"><h3>{coord?'Received records':'Assigned observations'}</h3><span>{records.length} records</span></div>
    <div className="record-list">{records.map(record=><button className={run.discrepancies[role]?.some(d=>d.source_id===record.id)?'has-error':''} key={record.id} onClick={()=>change(record.id)} aria-pressed={id===record.id}>{record.id}</button>)}</div>
    <div className="claim">
      <div className="micro">{coord?'Received from '+identity[owner][0]:'Source observation'}</div>
      <p>{input.claim}</p>
      <div className="status-line"><span>{input.status}</span><span>Confidence <b>{display(input.confidence)}</b></span></div>
      <div className="qualification"><strong>Qualification</strong>{display(input.qualification)}</div>
    </div>
    <h3>Field comparison</h3>
    <table><thead><tr><th>Field</th><th>{coord?'Received':'Input'}</th><th>{coord?'Reported':'Sent'}</th></tr></thead>
      <tbody>{fields.map(field=>{
        const equal=Boolean(output) && input[field]===output?.[field]
        const compact=equal&&(field==='claim'||(field==='qualification'&&input.qualification!==null))
        return <tr key={field} className={equal?'':'difference'}><td>{field}</td><td>{compact?'Original':display(input[field])}</td><td>{output?(compact?'Exact':display(output[field])):'Missing'}{equal?<Check/>:<CircleAlert/>}</td></tr>
      })}</tbody>
    </table>
    <div className={'notice '+(changed.length?'bad':'good')}>{changed.length?<CircleAlert/>:<CircleCheck/>}
      <div>{changed.length?<><strong>Changed at {identity[role][0]}</strong>Different from input · {(issue?.fields??changed).join(', ')}</>:<><strong>{coord?'Copied as received':'Preserved in handoff'}</strong>{upstream?'Confidence had already changed upstream.':'All fields match the recorded input.'}</>}</div>
    </div>
    {output && <Raw label="Recorded output for this ID" value={JSON.stringify(output,null,2)}/>}
  </>
}
function Messages({call}:{call:Call<Fact>}){
  return <>
    <h3>Recorded input</h3>
    {call.request_messages.map((message,i)=><Raw label={message.role==='system'?'System prompt':'User message'} value={message.content} key={i}/>)}
    <h3>Recorded output</h3>
    <Raw label="Raw model response" value={call.exact_response}/>
    <Raw label="Parsed response" value={JSON.stringify(call.parsed_response,null,2)}/>
  </>
}
function Coach({edit,cycle}:{edit:Edit;cycle:number}){
  const {proposal:p,version_diff:diff,selection}=edit
  return <div className="edit">
    <div className="micro">Cycle {cycle} · {identity[diff.role][0]} · {edit.operation}</div>
    <div className="edit-score"><GitPullRequest size={18}/>{fraction(selection.parent)} <ArrowRight size={16}/> {fraction(selection.candidate)} <small>Selection cohort</small></div>
    <p>Proposal {edit.admission} · Candidate compiled, tested and {edit.decision}.</p>
    <h3>Observed weakness</h3><code>{p.failure_ref}</code><p>{p.weakness}</p>
    <h3>Original instruction</h3><pre className="removed">{p.target}</pre>
    <h3>Coach replacement</h3><pre className="added">{p.text}</pre>
    <Raw label="Exact unified prompt diff" value={diff.unified_diff}/>
    <Raw label="Full parent prompt" value={diff.before}/>
    <Raw label="Full candidate prompt" value={diff.after}/>
    <h3>Coach prediction &amp; risk</h3><p>{p.prediction}</p>
    <Raw label="Raw Coach response" value={edit.call.exact_response}/>
    <dl><Row name="Parent" value={diff.parent_fingerprint}/><Row name="Child" value={diff.candidate_fingerprint}/></dl>
  </div>
}
export function Inspector({role,run,edit,focus}:{role:Agent;run:Run;edit:Edit;focus:string}){
  const coach=role==='coach'
  const call=coach?edit.call:callFor(run,role)
  const tabs=coach?['Prompt edit','Trace']:['Evidence','Messages','Trace']
  const [tab,setTab]=useState(tabs[0])
  const [id,change]=useState(()=>{
    if(coach)return ''
    const records=sources(run,role)
    return records.find(r=>r.id===focus)?.id??records.find(r=>r.id===run.discrepancies[role]?.[0]?.source_id)?.id??records[0].id
  })
  const title=identity[role][0]+(coach||role==='coordinator'?'':' Agent')
  return <aside className="inspector" aria-label="Evidence inspector">
    <div className="inspector-title"><AgentIcon role={role}/><div><div className="micro">{coach?'Optimization':'Evidence inspector'}</div><h2>{title}</h2></div><Fingerprint size={19}><title>Recorded data</title></Fingerprint></div>
    <div className="tab-strip">{tabs.map(t=><button aria-pressed={t===tab} key={t} onClick={()=>setTab(t)}>{t}</button>)}</div>
    <div className="inspector-body" key={tab+id}>
      {tab==='Trace'?<Trace call={call} run={coach?undefined:run}/>:coach?<Coach edit={edit} cycle={run.cycle}/>:tab==='Messages'?<Messages call={callFor(run,role)}/>:<EvidenceRecord run={run} role={role} id={id} change={change}/>}
    </div>
  </aside>
}

export function ConflictInspector({role,run}:{role:Role;run:Run<ConflictFact>}){
  const call=callFor(run,role)
  const input=sources(run,role)
  const [tab,setTab]=useState('Evidence')
  return <aside className="inspector"><div className="inspector-title"><AgentIcon role={role}/><div>
    <div className="micro">Evidence inspector</div><h2>{identity[role][0]}</h2></div></div>
    <div className="tab-strip">{['Evidence','Messages','Trace'].map(name=><button key={name} aria-pressed={tab===name} onClick={()=>setTab(name)}>{name}</button>)}</div>
    <div className="inspector-body">{tab==='Trace'?<Trace call={call} run={run}/>:tab==='Messages'?<Messages call={call}/>:<>
      <h3>{role==='coordinator'?'Received specialist records':'Assigned observations'}</h3>
      {input.map(fact=><div className="claim conflict-inspect-fact" key={fact.id}><strong><code>{fact.id}</code> · {fact.subject}</strong>
        <p>{fact.measure} · {fact.value===null?'null':fact.value} {fact.unit}</p>
        <small>{fact.condition} · {fact.status}</small>
      </div>)}
      <h3>{role==='coordinator'?'Reported conflicts':'Facts transmitted'}</h3>
      {call.parsed_response.conflicts?.map(({first,second})=><p key={JSON.stringify([first,second])}>
        <code className="raw-id">{first}</code> → <code className="raw-id">{second}</code>
      </p>)}
      <Raw label="Parsed output" value={JSON.stringify(call.parsed_response,null,2)}/>
      <Raw label="Raw model response" value={call.exact_response}/>
    </>}</div></aside>
}
