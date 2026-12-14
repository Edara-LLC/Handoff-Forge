import { useState } from 'react'
import { ArrowRight, ArrowUpRight, Check, CircleAlert, GitCompareArrows, GitFork, PenLine, RotateCcw, Workflow } from 'lucide-react'
import { useReplay } from '../hooks/useReplay'
import { AgentIcon, identity } from './CommunicationGraph'
import { PlaybackControls, Runtime } from './Runtime'
import { examples, fraction, journey, rate, sources, type Edit, type Evidence, type HoldoutExample, type Observation, type Role, type Run } from './evidence'

export type ReliabilityInspect=(role:Role,run:Run,focus?:string)=>void
const baseline=examples['natural-infrastructure']
const logs=examples['recovery-logs-57']
const idle=()=>{}
const pairReplay={id:'matched-story',events:['Specialist output','Coordinator intake','Final report'],interval:1450,initial:2}

export function Task({run,inspect}:{run:Run;inspect:ReliabilityInspect}){
  const cards = [
    ['logs','R02-L1','Application and service logs'],
    ['deployment','R02-D1','Changes, configuration and rollback'],
    ['infrastructure',baseline.id,'Resources and monitoring estimates']
  ] as const
  return <>
    <div className="task-grid">{cards.map(([role,id,description])=>{
      const fact=sources(run,role).find(item=>item.id===id)!
      return <button key={role} className="task-card" onClick={()=>inspect(role,run,id)}>
        <div className="task-agent"><AgentIcon role={role}/><div><strong>{identity[role][0]}</strong><small>{description}</small></div></div>
        <p>{fact.claim}</p><span>{fact.status}{fact.confidence!==null&&' · Confidence '+fact.confidence}</span>
      </button>
    })}</div>
    <div className="task-target"><Workflow size={22}/><div><strong>Coordinator</strong>
      <p>Consolidate the three reports and preserve each claim, verification status, confidence and qualification.</p></div></div>
    <p className="secondary-copy">A lowered confidence value can hide an important observation. An inflated value can make uncertain evidence look stronger than it is.</p>
    <details className="story-detail"><summary>Original task</summary><p>{run.context.task}</p></details>
  </>
}

export function Trail({chain,role,step=3,onStep}:{chain:Observation[];role:Role;step?:number;onStep?:(index:number)=>void}){
  const captions=['Original',identity[role][0]+' sent','Coordinator got','Final report']
  const changed=chain[0].confidence!==chain[1].confidence
  return <ol className="story-trail">{chain.map((fact,index)=>{
    const revealed=index<=step
    const firstChange=changed&&index===1&&revealed
    const content=<><span>{captions[index]}</span><strong>{revealed?(fact.confidence??'null'):'–'}</strong>{firstChange&&<small>First change</small>}</>
    return <li key={captions[index]} className={firstChange?'first-change':revealed&&index>0&&!changed?'exact':''}>
      {onStep?<button onClick={()=>onStep(index)} aria-current={step===index?'step':undefined}>{content}</button>:<div>{content}</div>}
      {index<3&&<ArrowRight className="trail-arrow" size={17} aria-hidden="true"/>}
    </li>
  })}</ol>
}

export function NaturalFailure({data,inspect}:{data:Evidence;inspect:ReliabilityInspect}){
  const [run]=data.runs['natural-infrastructure']
  const chain=journey(run,baseline.role,baseline.id)
  return <>
    <blockquote className="story-observation compact"><p>{chain[0].claim}</p><small>{chain[0].status} · {chain[0].qualification}</small></blockquote>
    <Runtime run={run} roles={data.cases.evidence_fidelity.roles} inspect={role=>inspect(role,run,baseline.id)} id={baseline.id} selected={baseline.role}/>
    <Trail chain={chain} role={baseline.role}/>
    <div className="story-note issue"><CircleAlert size={20}/><div><strong>The change happened at Infrastructure.</strong>
      <p>The Coordinator could only see the reported {chain[2].confidence} and copied it. It never received the original {chain[0].confidence}.</p></div></div>
    <p className="secondary-copy">Coordinator copies matched what arrived in <b>{fraction(data.natural.local)}</b> records. Across the entire system, only <b>{fraction(data.natural.joint)}</b> matched the original.</p>
  </>
}

export function Defect({data,inspect}:{data:Evidence;inspect:ReliabilityInspect}){
  return <>
    <div className="story-note experiment"><GitCompareArrows size={20}/><div><strong>We deliberately changed the Logs instruction.</strong>
      <p>The rule was injected to test whether the system could find and repair a reproducible communication fault. These are actual development outputs.</p></div></div>
    <pre className="quoted-instruction">{data.coach.proposal.target}</pre>
    <div className="fault-grid">{data.recovery.defects.map(({run,id})=>{
      const chain=journey(run,'logs',id)
      return <button key={id} onClick={()=>inspect('logs',run,id)}><span>{id}</span><strong>{chain[0].confidence}<ArrowRight size={19}/><em>{chain[1].confidence}</em></strong><small>Source → Logs</small></button>
    })}</div>
    <p className="secondary-copy"><b>{fraction(data.recovery.cycles[0].fidelity)}</b> records made it through the system unchanged on the defective development runs.</p>
  </>
}

export function Repair({edit}:{edit:Edit}){
  const role=identity[edit.version_diff.role][0]
  return <>
    <div className="proposal-meta"><AgentIcon role={edit.version_diff.role}/><strong>{role} Agent</strong><code>{edit.operation}</code><code>{edit.proposal.failure_ref}</code></div>
    <div className="discrepancy-list" aria-label="Observed development discrepancies supplied to the Coach">
      {edit.observations.map(({source_id,available,sent})=><div className="discrepancy" key={source_id}>
        <div><code>{source_id}</code><p>{available.claim}</p></div>
        <div className="change"><span>Source<b>{available.confidence}</b></span><ArrowRight size={18}/><span>{role} sent<b>{sent.confidence}</b></span></div>
      </div>)}
    </div>
    <div className="instruction-cards exact-edits">
      <section className="old"><span><AgentIcon role={edit.version_diff.role}/> Original instruction</span><p>{edit.proposal.target}</p></section>
      <ArrowRight className="swap-arrow" aria-hidden="true"/>
      <section className="new"><span><PenLine size={17}/> Exact replacement</span><p>{edit.proposal.text}</p></section>
    </div>
    <details className="story-detail"><summary>Coach’s predicted improvement and risk</summary><p>{edit.proposal.prediction}</p></details>
  </>
}

export function Comparison({runs,role,id,inspect}:{runs:Run[];role:Role;id:string;inspect:ReliabilityInspect}){
  const replay=useReplay(pairReplay,idle)
  const step=replay.cursor+1
  return <>
    <blockquote className="story-observation compact"><p>{journey(runs[0],role,id)[0].claim}</p>
      <small>{runs[0].case_id} · Rep {runs[0].repetition} · Same source record</small></blockquote>
    <div className="matched-trails">{runs.map((run,index)=><section key={run.arm} className={index?'repaired':''}>
      <div className="matched-title"><h3>{index?'After the edit':'Before the edit'}</h3>
        <button className="link" onClick={()=>{replay.pause();inspect(role,run,id)}}>Inspect {identity[role][0]} <ArrowUpRight size={14}/></button></div>
      <Trail chain={journey(run,role,id)} role={role} step={step} onStep={index=>replay.seek(index-1)}/>
    </section>)}</div>
    <PlaybackControls replay={replay} count={3} label="Replay both versions"
      caption={'Individual case · '+runs.map(r=>fraction(r.metrics!.primary)).join(' → ')+' records preserved'}/>
  </>
}

export function Selection({data,inspect,second=false}:{data:Evidence;inspect:ReliabilityInspect;second?:boolean}){
  const [example,setExample]=useState<'recovery-deployment-71'|'recovery-deployment-76'>('recovery-deployment-71')
  const edit=second?data.recovery.deployment:data.coach
  const runs=second?data.recovery.examples[example]:data.runs['recovery-logs-57']
  const id=second?(example==='recovery-deployment-71'?'FR06-D2':'FR08-D2'):logs.id
  const remaining=second?null:journey(runs[1],'infrastructure','FR05-I2')
  return <>
    <div className="selection-banner">
      <div><small>Fresh matched tests · {edit.trial.cases} cases, {edit.trial.pairs} pairs</small>
        <strong>{fraction(edit.selection.parent)} <ArrowRight size={24}/> {fraction(edit.selection.candidate)}</strong></div>
      <div><small>Evidence fidelity</small><strong>+{edit.trial.gain.toFixed(2)} pp</strong></div>
      <div><small>Controller selection</small><strong><Check size={23}/> Generation {second?'2':'1'}</strong></div>
    </div>
    <p className="secondary-copy">Both versions ran twice on each fresh case. All frozen selection checks passed.
      {second?' The new protocol retains the Logs repair and adds the Deployment improvement.':''}</p>
    {second && <div className="compact-choices" role="group" aria-label="Deployment case">
      <button aria-pressed={example==='recovery-deployment-71'} onClick={()=>setExample('recovery-deployment-71')}>FR06 · Confidence 71</button>
      <button aria-pressed={example==='recovery-deployment-76'} onClick={()=>setExample('recovery-deployment-76')}>FR08 · Confidence 76</button>
    </div>}
    <Comparison key={id} runs={runs} role={second?'deployment':'logs'} id={id} inspect={inspect}/>
    {remaining&&<button className="unfinished" onClick={()=>inspect('infrastructure',runs[1],remaining[0].id)}>
      <CircleAlert size={17}/> Infrastructure still changed {remaining[0].confidence} to {remaining[1].confidence} in both versions. <ArrowUpRight size={14}/>
    </button>}
  </>
}

export function LoopReturns({data}:{data:Evidence}){
  const next=data.coach.nextCycle
  return <>
    <div className="loop-return"><span><Check/> Logs repaired</span><ArrowRight/><span><RotateCcw/> Use Generation 1</span><ArrowRight/><span><Workflow/> Run the team again</span></div>
    <p className="focus-copy">Generation 1 became the actual parent in Cycle {next.cycle}, so the next search began with the Logs repair already in place.</p>
    <details className="story-detail"><summary>Starting protocol fingerprint</summary><pre>{next.parent}</pre></details>
  </>
}

export function Rejected({data}:{data:Evidence}){
  const result=data.recovery.rejection
  return <>
    <div className="story-note issue"><CircleAlert size={21}/><div><strong>Rejected before testing</strong>
      <p>The Coach picked a genuine Deployment discrepancy but asked to replace an instruction belonging to Logs.</p></div></div>
    <div className="proposal-meta"><AgentIcon role={result.role}/><strong>Deployment Agent</strong><code>{result.operation}</code><code>{result.proposal.failure_ref}</code></div>
    <div className="instruction-cards exact-edits"><section className="old"><span>Quoted Logs instruction</span><p>{result.proposal.target}</p></section>
      <ArrowRight className="swap-arrow"/><section className="old"><span>Controller decision</span><h3>Keep Generation 1</h3><p>No candidate compiled. No paired evaluation performed.</p></section></div>
    <details className="story-detail"><summary>Recorded compiler reason</summary><p>{result.reason}</p><pre>{result.retained}</pre></details>
  </>
}

export function Evolution({data}:{data:Evidence}){
  const [selected,setSelected]=useState(1)
  const cycles=data.recovery.cycles
  const selectedCycle=cycles.find(row=>row.cycle===selected)!
  return <>
    <div className="generation-strip">
      <span><b>Generation 0</b> Deliberate rounding</span><ArrowRight/><span><b>Generation 1</b> Logs repair</span><ArrowRight/><span><b>Generation 2</b> Logs and Deployment</span>
    </div>
    <div className="evolution" aria-label="Ten-cycle development progression">
      {cycles.map(row=><button key={row.cycle} aria-pressed={selected===row.cycle} onClick={()=>setSelected(row.cycle)}>
        <span className="cycle-value">{fraction(row.fidelity)}</span>
        <span className="cycle-track"><i style={{height:100*row.fidelity[0]/row.fidelity[1]+'%'}}/></span>
        <span>Cycle {row.cycle}</span><small>{fraction(row.explicit_confidence)}</small>
      </button>)}
    </div>
    <div className="chart-key">Top · total records preserved <span>Bottom · exact explicit confidence</span></div>
    <p className="cycle-events"><span>After 1 · Logs selected</span><span>After 2 · Rejected, parent kept</span><span>After 3 · Deployment selected</span></p>
    <p className="secondary-copy">Cycle {selected} measured {fraction(selectedCycle.fidelity)} before that cycle’s decision.
      {selectedCycle.decision==='development_ceiling'?' The Coach was skipped because these development cases reached their ceiling.':''}</p>
    <details className="story-detail"><summary>Cycle {selected} protocol fingerprints</summary>
      <p>Used for development</p><pre>{selectedCycle.parent}</pre><p>Retained after decision</p><pre>{selectedCycle.selected}</pre>
    </details>
  </>
}

const arms=['defective','original','recovered'] as const
const armName={defective:'Intentionally defective',original:'Original non-defective',recovered:'Autonomously improved'}
export function Holdout({data,inspect}:{data:Evidence;inspect:ReliabilityInspect}){
  const [id,setId]=useState<HoldoutExample>('holdout-FR09-r1')
  const [logsFocus,setLogsFocus]=useState(false)
  const residual=id.includes('FR11')
  const role=residual?'infrastructure':logsFocus?'logs':'deployment'
  const sourceId=residual?'FR11-I2':(id.includes('FR09')?'FR09':'FR12')+(logsFocus?'-L1':'-D2')
  const validation=data.recovery.validation
  return <>
    <div className="holdout-bars">{arms.map(arm=>{
      const {primary,confidence,qualification}=validation.arms[arm]
      return <div key={arm} className={arm==='recovered'?'recovered':''}><div><b>{armName[arm]}</b>
        <strong>{fraction(primary)} <small>{rate(primary)}</small></strong></div>
        <div className="score-track" aria-hidden="true"><i style={{width:rate(primary)}}/></div>
        <small>{fraction(confidence)} explicit confidence · {fraction(qualification)} qualifications</small>
      </div>
    })}</div>
    <div className="holdout-findings">
      <div className="story-note accepted"><Check size={19}/><div><strong>+{validation.comparisons.find(c=>c.id==='recovered_vs_defective')!.gain.toFixed(2)} pp vs defective · +{validation.comparisons.find(c=>c.id==='recovered_vs_original')!.gain.toFixed(2)} pp vs original</strong>
        <p>All three frozen comparisons passed. Restored {validation.injectedRestored} rounding errors and {validation.extraRestored} additional confidence occurrences vs original.</p></div></div>
      <p className="secondary-copy">Compared with the original, the improved protocol used {((validation.tokens-1)*100).toFixed(1)}% more tokens and {((validation.latency-1)*100).toFixed(1)}% more summed provider latency.</p>
    </div>
    {data.recovery.holdouts[id].length>0?<>
    <div className="compact-choices holdout-picker"><label>Recorded example <select aria-label="Holdout case" value={id} onChange={e=>setId(e.target.value as HoldoutExample)}>
      <option value="holdout-FR09-r1">FR09 · Repetition 1</option><option value="holdout-FR12-r2">FR12 · Repetition 2</option>
      <option value="holdout-FR11-r1">FR11 · Repetition 1</option><option value="holdout-FR11-r2">FR11 · Repetition 2</option>
    </select></label>{!residual&&<><button aria-pressed={!logsFocus} onClick={()=>setLogsFocus(false)}>Deployment</button><button aria-pressed={logsFocus} onClick={()=>setLogsFocus(true)}>Logs</button></>}</div>
    <div className="holdout-records" aria-label="Original, sent and final confidence">
      {arms.map(arm=>{
        const run=data.recovery.holdouts[id].find(run=>run.arm===arm)!
        const [original,sent,,final]=journey(run,role,sourceId)
        return <button key={arm} onClick={()=>inspect(role,run,sourceId)}><span>{armName[arm]}</span>
          <strong>{original.confidence} → {sent.confidence} → {final.confidence}</strong><ArrowUpRight size={14}/></button>
      })}
    </div>
    <button className="unfinished" onClick={()=>setId('holdout-FR11-r1')}><CircleAlert size={17}/> FR11 · Infrastructure still sent 0 for 71 in all three versions and both repetitions.</button>
    </>:<p className="secondary-copy">The submission shows aggregate holdout results. Authorized viewers can inspect individual traces under Results &amp; Verification.</p>}
  </>
}

export function Conclusion({data,switchCase,verify}:{data:Evidence;switchCase:()=>void;verify:()=>void}){
  return <>
    <div className="conclusion-mark"><GitFork size={34}/><div><b>Two selected edits</b><span>One improved protocol</span></div></div>
    <p className="focus-copy">HandoffForge repaired the deliberately introduced rounding fault, then repaired a separate weakness in Deployment. The final version preserved {fraction(data.holdout.recovered)} records on unseen benchmark cases, compared with {fraction(data.holdout.original)} for the original.</p>
    <div className="story-note accepted"><Check size={20}/><div><strong>Self-repair followed by recursive self-improvement</strong><p>The controller kept each measured improvement and used it for the next cycle.</p></div></div>
    <div className="actions"><button className="primary" onClick={switchCase}>Watch Conflict Detection <ArrowRight size={16}/></button><button className="secondary" onClick={verify}>Results &amp; Verification <ArrowUpRight size={15}/></button></div>
  </>
}
