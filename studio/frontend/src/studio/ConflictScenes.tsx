import { useState } from 'react'
import { ArrowRight, ArrowUpRight, Check, CircleAlert, GitCompareArrows } from 'lucide-react'
import { AgentIcon, identity } from './CommunicationGraph'
import { Runtime } from './Runtime'
import { Raw } from './Inspector'
import { callFor, fraction, sources, type ConflictFact, type ConflictResult, type Evidence, type Role, type Run } from './evidence'

export type ConflictInspect=(role:Role,run:Run<ConflictFact>)=>void
const specialists=['logs','deployment','database'] as const
const eastIds=['L1','D1','M1']
export function ConflictTask({run,inspect}:{run:Run<ConflictFact>;inspect:ConflictInspect}){
  return <>
    <div className="task-grid">{specialists.map((role,index)=>{
      const fact=sources(run,role).find(item=>item.id===eastIds[index])!
      return <button className="task-card" key={role} onClick={()=>inspect(role,run)}><div className="task-agent"><AgentIcon role={role}/><strong>{identity[role][0]}</strong></div>
        <p>{fact.id} · <b>{fact.value}% humidity</b></p><span>{fact.condition}</span></button>
    })}</div>
    <div className="task-target"><GitCompareArrows size={22}/><div><strong>Which readings actually disagree?</strong>
      <p>The Coordinator keeps every relevant observation and marks disagreements for the same target, measurement, unit and operating condition.</p></div></div>
    <p className="secondary-copy">Readings from different conditions, estimates and unknowns do not establish a conflict. Observations from the adjacent lobby fall outside this task.</p>
    <details className="story-detail"><summary>Original task</summary><p>{run.context.task}</p></details>
  </>
}

export function ConflictRuntime({data,run,inspect}:{data:Evidence;run:Run<ConflictFact>;inspect:ConflictInspect}){
  return <Runtime key={run.case_id+run.arm} roles={data.cases.conflict_detection.roles} run={run} inspect={role=>inspect(role,run)}
    preserved={run.arm==='candidate'?[...specialists]:undefined}/>
}

function ReportedPairs({run}:{run:Run<ConflictFact>}){
  const report=callFor(run,'coordinator').parsed_response
  const ids=new Set(report.facts.map(f=>f.id))
  return <div className="reported-pairs" aria-label="Pairs printed in the recorded response">
    {report.conflicts!.map(pair=>{
      const unknown=!ids.has(pair.first)||!ids.has(pair.second)
      return <div key={JSON.stringify(pair)} className={unknown?'issue':'accepted'}>
        {unknown?<CircleAlert size={17}/>:<Check size={17}/>}
        <code className="raw-id">{pair.first}</code><span>↔</span><code className="raw-id">{pair.second}</code>
        {unknown&&<small>Unknown source ID</small>}
      </div>
    })}
  </div>
}
export function ConflictFailure({run,inspect}:{run:Run<ConflictFact>;inspect:ConflictInspect}){
  const {end_to_end_exact:kept,end_to_end_conflicts:correct,primary,errors}=run.metrics!
  return <>
    <div className="conflict-expected"><span>L1 · 38% <ArrowRight size={14}/> M1 · 42%</span><span>D1 · 38% <ArrowRight size={14}/> M1 · 42%</span></div>
    <p className="secondary-copy">These are the two genuine disagreements. The Coordinator’s saved response contained these references.</p>
    <ReportedPairs run={run}/>
    <div className="story-note issue"><CircleAlert size={19}/><div><strong>The Coordinator had all seven facts.</strong>
      <p>The extra punctuation and trailing space after M1 prevented one genuine disagreement from matching its source record.</p></div></div>
    <p className="secondary-copy"><b>{fraction(kept!)}</b> facts retained · <b>{fraction(correct!)}</b> conflicts matched · <b>{fraction(primary)}</b> primary fidelity · <b>{errors?.inconsistent_conflict}</b> inconsistent pair</p>
    <button className="link" onClick={()=>inspect('coordinator',run)}>Inspect the exact recorded response <ArrowUpRight size={15}/></button>
  </>
}

export function ConflictProposal({edit}:{edit:Evidence['conflictStory']['edit']}){
  return <>
    <div className="proposal-meta"><AgentIcon role="coordinator"/><strong>Coordinator</strong><code>{edit.operation}</code><span>December 9 · Cycle 2</span></div>
    <div className="conflict-coach-inputs">{edit.observations.map(obs=><div key={obs.id}><strong>{obs.id} · {obs.kind==='missing_conflict'?'Missed disagreement':'False disagreement'}</strong>
      {obs.available.map(fact=><p key={fact.id}>{fact.subject} · {fact.id} · {fact.value} {fact.unit}</p>)}</div>)}</div>
    <p className="secondary-copy">The Coach used these development records. The east-lobby match was a later selection trial.</p>
    <div className="story-note accepted"><GitCompareArrows size={21}/><div><strong>Exact appended instruction</strong><p>{edit.amendment}</p></div></div>
    <Raw label="Original instruction" value={edit.version_diff.before}/>
    <Raw label="Resulting instruction" value={edit.version_diff.after}/>
    <Raw label="Exact prompt diff" value={edit.version_diff.unified_diff}/>
  </>
}

export function ConflictComparison({data,inspect}:{data:Evidence;inspect:ConflictInspect}){
  const [maple,setMaple]=useState(false)
  const [after,setAfter]=useState(true)
  const [before,child]=data.conflictStory.runs[maple?'conflict-selection-04-r2':'conflict-selection-03-r2']
  const run=after?child:before
  const bm=before.metrics!,cm=child.metrics!
  return <>
    <div className="conflict-compare-toolbar compact-choices">
      <button aria-pressed={!maple} onClick={()=>setMaple(false)}>East lobby</button><button aria-pressed={maple} onClick={()=>setMaple(true)}>Maple wing</button>
      <span/>
      <button aria-pressed={!after} onClick={()=>setAfter(false)}>Before</button><button aria-pressed={after} onClick={()=>setAfter(true)}>After</button>
    </div>
    <div className="conflict-improved-grid">
      <ConflictRuntime data={data} run={run} inspect={inspect}/>
      <section><h3>{after?'Improved protocol':'Original protocol'}</h3><ReportedPairs run={run}/>
        <button className="link" onClick={()=>inspect('coordinator',run)}>Inspect Coordinator <ArrowUpRight size={14}/></button></section>
    </div>
    <div className="conflict-match-scores" aria-label="Matched case before and after scores">
      <span>Facts preserved <b>{fraction(bm.end_to_end_exact!)} → {fraction(cm.end_to_end_exact!)}</b></span>
      <span>Correct conflicts <b>{fraction(bm.end_to_end_conflicts!)} → {fraction(cm.end_to_end_conflicts!)}</b></span>
      <span>Primary fidelity <b>{fraction(bm.primary)} → {fraction(cm.primary)}</b></span>
      <span>Inconsistent pairs <b>{bm.errors?.inconsistent_conflict??0} → {cm.errors?.inconsistent_conflict??0}</b></span>
    </div>
  </>
}

export function ConflictResultCard({record,title}:{record:ConflictResult;title:string}){
  const {before,after}=record
  return <section className="conflict-result-card">
    <div className="matched-title"><h3>{title}</h3><span className={record.passed?'good-label':'warn-label'}>
      {record.passed?'Passed all gates':record.passed===null?'No official verdict':'Failed case-level checks'}</span></div>
    <strong className="conflict-score">{before.percent.toFixed(2)}% <ArrowRight size={22}/> {after.percent.toFixed(2)}%</strong>
    <p className="secondary-copy">+{record.gain.toFixed(2)} percentage points · {fraction(before.correct)} → {fraction(after.correct)} correct conflicts · {before.missed} → {after.missed} missed</p>
    {record.passed&&<p>{before.inconsistent} → {after.inconsistent} inconsistent pairs.</p>}
    {record.failures&&<p>{record.failures} case-level regressions despite the higher aggregate score.</p>}
    {record.error&&<><p>{before.falseConflicts} → {after.falseConflicts} distinct false conflicts. Evidence preserved {fraction(before.facts)} in both arms.</p>
      <p>Gain below the +{record.minimum}-point threshold. The comparator divided by zero on cases with no expected conflicts. <code>{record.error}</code></p></>}
  </section>
}

export function ConflictSelection({data}:{data:Evidence}){
  const {selection,retainedCycles,edit}=data.conflictStory
  return <>
    <ConflictResultCard title="Matched selection · Cycle 2" record={selection}/>
    <div className="story-note accepted"><Check size={22}/><div><strong>The controller selected the new Coordinator instruction.</strong>
      <p>It became the next parent and was retained through cycles {retainedCycles[0]}–{retainedCycles.at(-1)}.</p></div></div>
    <details className="story-detail"><summary>Selected protocol fingerprint</summary><pre>{edit.version_diff.candidate_fingerprint}</pre></details>
  </>
}

export function ConflictHoldout({data}:{data:Evidence}){
  return <>
    <div className="conflict-holdout-grid"><ConflictResultCard title="First independent holdout" record={data.conflictStory.first}/>
      <ConflictResultCard title="Follow-up holdout · descriptive results" record={data.conflictStory.followup}/></div>
    <div className="story-note experiment"><CircleAlert size={21}/><div><strong>Independent acceptance remains unestablished.</strong>
      <p>Reporting improved at selection. The first holdout failed case-level checks, and the follow-up run completed without an official verdict.</p></div></div>
  </>
}
