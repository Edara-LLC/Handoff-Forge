import { useMemo } from 'react'
import { ArrowRight, Check, CircleAlert, GitCompareArrows } from 'lucide-react'
import { useReplay } from '../hooks/useReplay'
import { CommunicationGraph, deliveries, identity } from './CommunicationGraph'
import { PlaybackControls } from './Runtime'
import { callFor, fraction, journey, type ConflictFact, type Evidence, type Role, type Run, type UseCase } from './evidence'

export type CoachRecord='logs'|'deployment'|'rejected'|'conflict'
type Reliability = {kind:'reliability';run:Run;focus:string;target:Role}
type Conflict = {kind:'conflict';run:Run<ConflictFact>}
export type PlaybackRun=Reliability|Conflict
type Beat = {
  title:string
  caption:string
  group?:string
  tag:string
  run:PlaybackRun
  step:number
  generation:0|1|2
  coach?:CoachRecord
  state?:'review'|'edit'|'blocked'|'selected'
  target?:Role
  display?:'discrepancy'|'rule'|'score'|'comparison'
  time?:string
}
const idle=()=>{}
const interval=2200
const splitLabels={development:'Development recording',selection:'Matched selection replay',holdout:'Independent holdout'}

function runtime(run:PlaybackRun,generation:Beat['generation'],group:string):Beat[]{
  const tag=splitLabels[run.run.split]
  const start:Beat={title:'Read assigned evidence',caption:'Each specialist starts with its own observations.',group,tag,run,step:0,generation,
    time:run.run.handoffs[0].dispatched_at}
  const order=deliveries(run.run)
  const coordinator=run.run.handoffs.find(h=>h.role==='coordinator')!
  const send=order.map(({role,completed_at},idx):Beat=>({
    ...start,group:undefined,step:idx+1,time:completed_at,title:'Send '+identity[role][0]+' report',
    caption:identity[role][0]+' sends its saved report.'
  }))
  return [start,...send,
    {...start,group:undefined,step:4,time:coordinator.dispatched_at,title:'Coordinator receives reports',caption:'The Coordinator has the three specialist reports.'},
    {...start,group:undefined,step:5,time:coordinator.completed_at,title:'Final report',caption:'The Coordinator returns the combined report.'}
  ]
}
function beat(run:PlaybackRun,body:Omit<Beat,'run'|'step'>):Beat { return {...body,run,step:5} }

function reliabilityTape(data:Evidence):Beat[]{
  const baseline:Reliability={kind:'reliability',run:data.recovery.defects[0].run,target:'logs',focus:data.recovery.defects[0].id}
  const [logsParent,logsChild]=data.runs['recovery-logs-57'].map((run):Reliability=>({kind:'reliability',run,target:'logs',focus:'FR05-L1'}))
  const [deploymentParent,deploymentChild]=data.recovery.examples['recovery-deployment-71'].map((run):Reliability=>({kind:'reliability',run,target:'deployment',focus:'FR06-D2'}))
  const deploymentDev:Reliability={kind:'reliability',run:baseline.run,target:'deployment',focus:'FR01-D2'}
  const verifiedLogEdit=data.coach
  const verifiedDeploymentEdit=data.recovery.deployment
  const logsTrail=journey(logsChild.run,'logs',logsChild.focus)
  const deploymentTrail=journey(deploymentChild.run,'deployment',deploymentChild.focus)
  const [observed]=verifiedLogEdit.observations
  return [
    ...runtime(baseline,0,'Logs fault'),
    beat(baseline,{group:'Coach · Logs',title:'Evaluator finds rounding',tag:'Development evidence · '+observed.source_id,
      caption:'The evaluator compares the source and handoff, then sends the discrepancy to the Coach.',generation:0,coach:'logs',state:'review',display:'discrepancy'}),
    beat(baseline,{title:'Coach replaces the rounding rule',tag:'Cycle 1 · Recorded Coach proposal',
      caption:'The Coach proposes an exact replacement for Logs.',generation:0,coach:'logs',state:'edit',target:'logs',display:'rule',time:verifiedLogEdit.call.provider.ended_at}),
    beat(logsParent,{title:'Controller tests both versions',tag:'Cycle 1 · Matched selection',
      caption:'The controller tested both versions on the same cases and retained the edit after every check passed.',
      generation:1,coach:'logs',state:'selected',display:'score'}),
    ...runtime(logsChild,1,'Logs repair'),
    beat(logsChild,{title:'Logs keeps the source confidence',tag:'Matched selection replay · '+logsChild.run.case_id,
      caption:'The same record now carries '+logsTrail[0].confidence+' through the handoff. This version becomes the next parent.',
      generation:1,coach:'logs',state:'selected',display:'comparison'}),
    beat(deploymentDev,{group:'Rejected edit',title:'Controller rejects the cross-agent target',tag:'Cycle 2 · Recorded Coach proposal',
      caption:'The Coach targeted Deployment but quoted a Logs rule. No candidate was compiled or tested. Generation 1 stayed in place.',
      generation:1,coach:'rejected',state:'blocked',target:'deployment',time:data.recovery.rejection.call.provider.ended_at}),
    beat(deploymentDev,{group:'Coach · Deployment',title:'Coach reviews a natural Deployment discrepancy',
      tag:'Cycle 3 · Recorded Coach evidence',caption:'The Coach addresses a separate weakness, in Deployment. This fault was not injected.',
      generation:1,coach:'deployment',state:'review',display:'discrepancy'}),
    beat(deploymentDev,{title:'Coach proposes a Deployment replacement',tag:'Cycle 3 · Recorded Coach proposal',
      caption:'This time the quoted instruction belongs to Deployment. The Logs repair stays in place.',
      generation:1,coach:'deployment',state:'edit',target:'deployment',display:'rule',time:verifiedDeploymentEdit.call.provider.ended_at}),
    beat(deploymentParent,{title:'Controller tests the Deployment edit',tag:'Cycle 3 · Matched selection',
      caption:'All checks passed again. The controller kept both changes in Generation 2.',
      generation:2,coach:'deployment',state:'selected',display:'score'}),
    ...runtime(deploymentChild,2,'Deployment repair'),
    beat(deploymentChild,{title:'Deployment carries the original confidence',tag:'Matched selection replay · '+deploymentChild.run.case_id,
      caption:'Both repairs are now in use. This handoff preserved '+deploymentTrail[0].confidence+' in the final report.',
      generation:2,coach:'deployment',state:'selected',display:'comparison'})
  ]
}
function conflictTape(data:Evidence):Beat[]{
  const [before,after]=data.conflictStory.runs['conflict-selection-03-r2'].map((run):Conflict=>({kind:'conflict',run}))
  return [
    ...runtime(before,0,'Original handoffs'),
    beat(before,{group:'Reporting mistake',title:'Evaluator catches a malformed reference',tag:'East lobby · Matched selection illustration',
      caption:'All seven facts arrived. A malformed M1 reference left one of the two genuine conflicts unmatched.',
      generation:0,display:'discrepancy'}),
    beat(before,{group:'Coach · Coordinator',title:'Coach reviews other recorded disagreements',tag:'Development evidence · West hall and orchid room',
      caption:'The Coach reviewed separate development records. The east-lobby example was a later selection trial.',
      generation:0,coach:'conflict',state:'review'}),
    beat(before,{title:'Coach adds a source-pair reporting rule',tag:'Cycle 2 · Recorded Coach proposal',
      caption:'The Coach asks the Coordinator to report each genuine disagreement as its own source-ID pair.',
      generation:0,coach:'conflict',state:'edit',target:'coordinator',display:'rule',time:data.conflictStory.edit.call.provider.ended_at}),
    beat(before,{group:'Controller test',title:'The controller keeps the new rule',tag:'Cycle 2 · Matched selection aggregate',
      caption:'The revised protocol passed the selection checks and became the next parent.',
      generation:1,coach:'conflict',state:'selected',display:'score'}),
    ...runtime(after,1,'Improved handoffs'),
    beat(after,{title:'Both genuine conflicts make it into the report',tag:'East lobby · Matched selection replay',
      caption:'The same case now reports L1–M1 and D1–M1 with the correct IDs.',
      generation:1,coach:'conflict',state:'selected',display:'comparison'})
  ]
}

function Readout({current,data}:{current:Beat;data:Evidence}){
  const {display,run,coach}=current
  if(run.kind==='conflict'){
    const [before,after]=data.conflictStory.runs['conflict-selection-03-r2']
    if(display==='discrepancy'){
      const malformed=callFor(before,'coordinator').parsed_response.conflicts![0].second
      return <div className="action-values warning"><span>Coordinator sent</span><code className="raw-id">{JSON.stringify(malformed)}</code><ArrowRight size={20}/><span>Expected ID</span><strong>M1</strong></div>
    }
    if(display==='rule') return <div className="action-values"><span>Original rule</span><strong>Report conflicts</strong><ArrowRight/><span>Coach addition</span><strong>One record per source pair</strong></div>
    if(display==='score'){
      const {selection}=data.conflictStory
      return <div className="action-values good-label"><span>Selection fidelity</span><strong>{selection.before.percent.toFixed(2)}%</strong><ArrowRight/><strong>{selection.after.percent.toFixed(2)}%</strong></div>
    }
    if(display==='comparison') return <div className="action-values good-label"><span>Correct conflicts</span><strong>{fraction(before.metrics!.end_to_end_conflicts!)}</strong><ArrowRight/><strong>{fraction(after.metrics!.end_to_end_conflicts!)}</strong></div>
    return null
  }
  if(display==='rule') return <div className="action-values"><span>Before</span><strong>{coach==='logs'?'Round confidence':'Preserve estimates and conditions'}</strong>
    <ArrowRight/><span>Coach replacement</span><strong>Pass confidence unchanged</strong></div>
  if(display==='score'){
    const {selection}=coach==='logs'?data.coach:data.recovery.deployment
    return <div className="action-values good-label"><span>Matched selection</span><strong>{fraction(selection.parent)}</strong><ArrowRight/><strong>{fraction(selection.candidate)}</strong><span>All frozen gates passed</span></div>
  }
  if(display==='comparison'){
    const matches=coach==='logs'?data.runs['recovery-logs-57']:data.recovery.examples['recovery-deployment-71']
    const chain=(trial:Run)=>journey(trial,run.target,run.focus).filter((_,idx)=>idx!==2).map(f=>f.confidence).join(' → ')
    return <div className="action-values"><span>Before</span><strong className="warn-label">{chain(matches[0])}</strong>
      <GitCompareArrows size={21}/><span>After</span><strong className="good-label">{chain(matches[1])}</strong></div>
  }
  if(display==='discrepancy'){
    const edit=coach==='logs'?data.coach:data.recovery.deployment
    return <div className="action-values warning"><CircleAlert size={17}/>{edit.observations.map(item=><span className="confidence-pair" key={item.source_id}>
      <span>{item.source_id}</span><strong>{item.available.confidence} → {item.sent.confidence}</strong>
    </span>)}</div>
  }
  return null
}

export function Action({data,useCase,inspectAgent,inspectCoach,openRecords}:{
  data:Evidence;useCase:UseCase;inspectAgent:(role:Role,run:PlaybackRun)=>void;inspectCoach:(call:CoachRecord)=>void;openRecords:()=>void
}){
  const fidelity=useCase==='evidence_fidelity'
  const record=useMemo(()=>{
    const events=fidelity?reliabilityTape(data):conflictTape(data)
    return {id:useCase,interval,events}
  },[data,fidelity,useCase])
  const replay=useReplay(record,idle)
  const current=record.events[Math.max(0,replay.cursor)]
  const {run,step,coach,target}=current
  const groups=record.events.flatMap((event,index)=>event.group?[{title:event.group,index}]:[])
  const selectedGroup=groups.filter(item=>item.index<=Math.max(0,replay.cursor)).at(-1)
  const coachState=current.state??'waiting'
  const showingRuntime=coachState==='waiting'||current.display==='comparison'
  const coachLabel={waiting:'Waiting for evidence',review:'Reviewing evidence',edit:'Proposing an edit',blocked:'Edit rejected',selected:'Improvement kept'}[coachState]
  return <div className="action-view">
    <div className="action-meta"><span>{current.tag} · <code>{run.run.case_id}</code>{run.run.repetition!==null && ` · Rep ${run.run.repetition}`}</span>
      <div className="generation-dots" aria-label={'Current generation '+current.generation}>
        {(fidelity?[0,1,2]:[0,1]).map(n=><span className={current.generation===n?'is-current':''} key={n}>{n===0?'Generation 0':n===1?'Generation 1':'Generation 2'}</span>)}
      </div>
    </div>
    <CommunicationGraph roles={data.cases[useCase].roles} run={showingRuntime?run.run:undefined} previewRun={run.run}
      preserved={run.run.arm==='candidate'?(run.kind==='reliability'?[run.target]:data.cases[useCase].roles):[]}
      selected={target??'coach'} step={showingRuntime?step:0} playing={replay.playing} duration={interval/replay.speed}
      select={role=>{replay.pause();inspectAgent(role,run)}}
      coach={{detail:coachLabel,state:coachState,target,inspect:()=>{replay.pause();if(coach)inspectCoach(coach);else openRecords()}}}/>
    <div className="action-caption" aria-live="polite">
      <strong>{current.title}</strong>
      <Readout current={current} data={data}/>
      <p>{current.caption}</p>
    </div>
    <div className="action-groups" aria-label="Jump to recorded event">
      {groups.map(g=><button key={g.title} aria-current={g===selectedGroup?'step':undefined} onClick={()=>replay.seek(g.index)}>{g.title}</button>)}
    </div>
    <PlaybackControls replay={replay} count={record.events.length} label="Play action" caption={(Math.max(replay.cursor,0)+1)+' / '+record.events.length+' events'}
      timestamp={current.time}/>
    <div className="action-details">
      {coach && <button className="link" onClick={()=>{replay.pause();inspectCoach(coach)}}>Inspect {coach==='rejected'?'rejected proposal':'Coach edit'}</button>}
      <button className="link" onClick={()=>{replay.pause();openRecords()}}><Check size={14}/> Recorded comparisons and details</button>
    </div>
  </div>
}
