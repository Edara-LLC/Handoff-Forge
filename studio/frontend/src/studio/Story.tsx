import { useEffect, useRef, useState } from 'react'
import { ArrowLeft, ArrowRight, ArrowUpRight, Check, CircleAlert, Maximize2, Minimize2, RotateCcw, X } from 'lucide-react'
import { AgentIcon, identity } from './CommunicationGraph'
import { ConflictInspector, Inspector, Raw, Trace } from './Inspector'
import { Evolution, Holdout, NaturalFailure, Defect, Repair, Selection, Rejected } from './ReliabilityScenes'
import { ConflictComparison, ConflictFailure, ConflictHoldout, ConflictProposal, ConflictRuntime } from './ConflictScenes'
import { Action, type CoachRecord, type PlaybackRun } from './Action'
import { examples, fraction, journey, rate, sources, type Evidence, type Role, type Run, type UseCase } from './evidence'

const stages=['Meet the Agents','Meet the Coach','Use Case and Problem','HandoffForge in Action','Results','Conclusion']
type Inspection={kind:'runtime';role:Role;record:PlaybackRun}|{kind:'coach';record:CoachRecord}|{kind:'archive';topic:'problem'|'action'|'results'}
const duties:Record<Role,string>={
  logs:'Examines application and service logs.',
  deployment:'Examines software changes and configurations.',
  infrastructure:'Examines resources and monitoring evidence.',
  database:'Checks a separate channel of facility observations.',
  coordinator:'Combines the specialists’ reports.'
}
const versions=['defective','original','recovered'] as const
const versionNames={defective:'Defective',original:'Original',recovered:'Improved'}

function Team({roles}:{roles:Role[]}){
  return <div className="meet-team" aria-label="Runtime agents">
    {roles.map(role=><article className={'meet-agent '+role} key={role}>
      <AgentIcon role={role}/><h3>{identity[role][0]}{role==='coordinator'?'':' Agent'}</h3><p>{duties[role]}</p>
    </article>)}
  </div>
}
function MeetCoach(){
  return <div className="meet-coach-layout">
    <div className="meet-coach"><div className="coach-signal"><div className="signal-ring"/><div className="signal-main"><AgentIcon role="coach"/></div></div><h3>Coach</h3></div>
    <ul><li>Finds communication weaknesses in recorded handoffs.</li><li>Proposes a targeted change to an agent’s instructions.</li><li>Uses recorded outcomes to inform the next proposal.</li></ul>
    <div className="intro-loop">{['Observe','Propose','Test','Improve','Repeat'].map((word,index)=><span key={word}>{index>0&&<ArrowRight size={17}/>}<b>{word}</b></span>)}</div>
    <p className="controller-note"><Check size={17}/> The Coach proposes. The controller validates, tests and selects.</p>
  </div>
}
function EvidenceFidelityProblem({data}:{data:Evidence}){
  const [run]=data.runs['natural-infrastructure']
  const {role,id}=examples['natural-infrastructure']
  const [memorySource,memorySent,memoryReceived,memoryFinal]=journey(run,role,id)
  const [fault]=data.recovery.defects
  const [logsSource,logsSent,logsReceived]=journey(fault.run,'logs',fault.id)
  const handoff=[
    {label:'Infrastructure received',confidence:memorySource.confidence,note:'Original confidence'},
    {label:'Infrastructure sent',confidence:memorySent.confidence,note:'The error starts here',changed:true},
    {label:'Coordinator reported',confidence:memoryFinal.confidence,note:`Copied the ${memoryReceived.confidence} it received`}
  ]
  return <>
    <p className="scenario-line">When agents pass along a finding, <b>Evidence Fidelity</b> means keeping what the source said and how certain it was. Here, the agents are preparing a summary for the next engineer on shift.</p>
    <div className="fidelity-story">
      <section aria-labelledby="memory-example">
        <h3 id="memory-example" className="memory-heading">The problem in the original handoff</h3>
        <blockquote className="story-observation"><p>{memorySource.claim}</p>
          <small>69% is the estimated share of the memory limit in use. {memorySource.confidence}/100 is the source’s confidence in that estimate.</small>
        </blockquote>
        <ol className="problem-flow fidelity-handoff" aria-label="Recorded confidence at each step">
          {handoff.map(({label,confidence,note,changed},index)=><li key={label} className={changed?'first-change':''}>
            <span>{label}</span><strong>{confidence}<small>/100</small></strong><p>{note}</p>
            {index<handoff.length-1&&<ArrowRight size={20} aria-hidden="true"/>}
          </li>)}
        </ol>
        <p className="scenario-line">The estimate stayed at 69%, but the Coordinator never saw the original confidence. The final report made the estimate look much less reliable than the source indicated.</p>
      </section>
      <section className="fidelity-repair" aria-labelledby="confidence-repair">
        <h3 id="confidence-repair">How HandoffForge responds</h3>
        <ol>
          <li><b>Find where it changed</b><p>The evaluator compares saved messages. Infrastructure received {memorySource.confidence} and sent {memorySent.confidence}, so that’s where the error started.</p></li>
          <li><b><AgentIcon role="coach"/> Propose a change</b><p>The Coach chose this error and asked Infrastructure to check the original confidence before changing it and explain any change.</p></li>
          <li><b>Test the new instruction</b><p>The controller compared both versions on the same cases and kept the edit after it passed the checks.</p></li>
        </ol>
        <p className="fidelity-followup">The selected version kept {memorySource.confidence}/100 in all six later runs of this example. On separate test cases, both versions preserved every record.</p>
      </section>
    </div>
    <details className="story-detail controlled-example">
      <summary>Separate controlled experiment · why 67 became 70</summary>
      <blockquote className="story-observation"><p>{logsSource.claim}</p></blockquote>
      <p>The source assigned {logsSource.confidence} out of 100. As part of the test, the Logs Agent was told to round confidence scores on suspected observations to the nearest ten. It sent {logsSent.confidence}, and the Coordinator received {logsReceived.confidence}. The same observation looked more certain without any new evidence.</p>
    </details>
  </>
}

function Problem({data,useCase,choose,open}:{data:Evidence;useCase:UseCase;choose:(id:UseCase)=>void;open:()=>void}){
  const fidelity=useCase==='evidence_fidelity'
  const [east]=data.conflictStory.runs['conflict-selection-03-r2']
  return <>
    <div className="compact-choices" role="group" aria-label="Choose a use case">
      <button aria-pressed={fidelity} onClick={()=>choose('evidence_fidelity')}>Evidence Fidelity</button>
      <button aria-pressed={!fidelity} onClick={()=>choose('conflict_detection')}>Conflict Detection</button>
    </div>
    {fidelity?<EvidenceFidelityProblem data={data}/>:<>
      <p className="scenario-line"><b>What the agents do.</b> Three specialists report humidity readings for the east lobby. The Coordinator keeps the original readings and lists every pair that disagrees under the same conditions.</p>
      <div className="problem-flow humidity-flow" aria-label="Recorded humidity readings">
        {(['logs','deployment','database'] as const).map((role,i)=>{
          const sample=sources(east,role).find(f=>f.id===['L1','D1','M1'][i])!
          return <div key={role}><span><AgentIcon role={role}/> {identity[role][0]} · Reading {sample.id}</span><strong>{sample.value}% <small>humidity</small></strong></div>
        })}
      </div>
      <p className="scenario-line"><b>What the numbers mean.</b> These percentages measure humidity. All three readings describe the same lobby under the same confirmed occupancy condition. Logs and Deployment agree at 38%. Database reports 42%, so its reading disagrees with each of the other two.</p>
      <p className="scenario-line"><b>What went wrong.</b> The Coordinator kept all the readings, but mistyped the Database reading’s ID in one pair. The evaluator could match only one of the two real disagreements to the original records.</p>
    </>}
    <button className="link scene-detail-link" onClick={open}>Inspect recorded evidence <ArrowUpRight size={15}/></button>
  </>
}

function StoryResults({data,fidelity,details}:{data:Evidence;fidelity:boolean;details:()=>void}){
  const {validation}=data.recovery
  if(!fidelity){
    const {selection,first,followup}=data.conflictStory
    return <>
      <div className="compact-result-main"><div><span>Selection fidelity</span><strong>{selection.before.percent.toFixed(2)}% → {selection.after.percent.toFixed(2)}%</strong></div>
        <div><span>Correct conflicts</span><strong>{fraction(selection.before.correct)} → {fraction(selection.after.correct)}</strong></div></div>
      <div className="compact-result-warnings">
        <div><CircleAlert/><b>First independent holdout</b><span>Failed {first.failures} case-level regression checks.</span></div>
        <div><CircleAlert/><b>Follow-up holdout</b><span>No official verdict. The gain of +{followup.gain.toFixed(2)} points fell below the +{followup.minimum}-point requirement.</span></div>
      </div>
      <button className="link scene-detail-link" onClick={details}>Independent scores and comparator details <ArrowUpRight size={15}/></button>
    </>
  }
  return <>
    <div className="flagship-results">
      <section className="compact-development">
        <h3>Development · ten cycles</h3><Evolution data={data}/>
      </section>
      <section className="compact-holdout"><h3>Independent three-arm holdout</h3>
        <div className="holdout-bars">{versions.map(version=>{
          const {primary}=validation.arms[version]
          return <div key={version} className={version==='recovered'?'recovered':''}>
            <div><b>{versionNames[version]}</b><strong>{rate(primary)} <small>{fraction(primary)}</small></strong></div>
            <div className="score-track"><i style={{width:rate(primary)}}/></div>
          </div>
        })}</div>
        <div className="holdout-gains">
          {validation.comparisons.filter(record=>record.id.startsWith('recovered')).map(record=><span key={record.id}><b>+{Number(record.gain.toFixed(2))} pp</b> vs {record.id.endsWith('defective')?'defective':'original'}</span>)}
        </div>
        <p><Check size={17}/> All three frozen comparisons passed.</p>
        <button className="link warn-label" onClick={details}><CircleAlert size={15}/> Infrastructure still reported 0 instead of 71</button>
      </section>
    </div>
    <button className="link scene-detail-link" onClick={details}>Holdout recordings, confidence and evaluation gates <ArrowUpRight size={15}/></button>
  </>
}

function Finish({data,fidelity,verify}:{data:Evidence;fidelity:boolean;verify:()=>void}){
  return <>
    <div className="conclusion-mark"><AgentIcon role="coach"/><div><b>{fidelity?'Self-repair followed by recursive self-improvement':'Measure the effect of every edit'}</b>
      <span>{fidelity?'Two controller-selected edits. One improved protocol.':'Conflict reporting improved during selection.'}</span></div></div>
    <p className="focus-copy">HandoffForge observes agent communication, proposes targeted changes, tests them and retains the improvements that work.</p>
    {fidelity&&<p className="scenario-line">It repaired the injected fault, then a separate natural weakness. The final protocol preserved {fraction(data.holdout.recovered)} records on the independent synthetic benchmark versus {fraction(data.holdout.original)} for the original.</p>}
    <div className="actions"><button className="primary" onClick={verify}>Recorded evidence <ArrowUpRight size={16}/></button>
      <a className="secondary" href={data.projectUrl} target="_blank" rel="noreferrer">CoreWeave Agent Lens <ArrowUpRight size={16}/></a></div>
  </>
}

export function Story({data,useCase,initialStage=0,choose}:{
  data:Evidence;useCase:UseCase;initialStage?:number;choose:(useCase:UseCase,anchor?:'problem'|'validation')=>void
}){
  const [stage,setStage]=useState(initialStage)
  const [inspection,setInspection]=useState<Inspection>()
  const [presentation,setPresentation]=useState(false)
  const title=useRef<HTMLHeadingElement>(null)
  const dialog=useRef<HTMLDialogElement>(null)
  const root=useRef<HTMLDivElement>(null)
  const fidelity=useCase==='evidence_fidelity'
  const last=stage===5
  const verify=()=>{location.hash='/results'}
  function inspect(selection:Inspection){
    setInspection(selection)
    if(!dialog.current?.open)dialog.current?.showModal()
  }
  const openCoach=(record:CoachRecord)=>inspect({kind:'coach',record})
  const openRecords=(topic:'problem'|'action'|'results')=>inspect({kind:'archive',topic})
  const openRuntime=(role:Role,run:Run,focus='')=>inspect({kind:'runtime',role,record:{kind:'reliability',run,focus,target:role}})
  const openAgent=(role:Role,record:PlaybackRun)=>inspect({kind:'runtime',role,record})
  function navigate(next:number){
    setStage(Math.max(0,Math.min(next,stages.length-1)))
    requestAnimationFrame(()=>title.current?.focus())
  }
  async function togglePresentation(){
    if(presentation){
      setPresentation(false)
      if(document.fullscreenElement===root.current)await document.exitFullscreen?.()
      return
    }
    setPresentation(true)
    try {await root.current?.requestFullscreen?.()} catch { /* The expanded layout also works without browser fullscreen. */ }
  }
  useEffect(()=>{
    const fullscreen=()=>setPresentation(document.fullscreenElement===root.current)
    document.addEventListener('fullscreenchange',fullscreen)
    return ()=>document.removeEventListener('fullscreenchange',fullscreen)
  },[])
  useEffect(()=>{
    function key(event:KeyboardEvent){
      if(dialog.current?.open||event.ctrlKey||event.altKey||event.metaKey||event.repeat) return
      if(event.target instanceof HTMLElement&&event.target.closest('input,select,textarea,[contenteditable=true]')) return
      if(event.key==='ArrowRight'||event.key==='ArrowLeft'){
        event.preventDefault()
        if(event.shiftKey && stage===3){
          const label=event.key==='ArrowRight'?'Next event':'Previous event'
          root.current?.querySelector<HTMLButtonElement>('button[aria-label="'+label+'"]')?.click()
        }else navigate(stage+(event.key==='ArrowRight'?1:-1))
      }
      if(event.key.toLowerCase()==='f'){event.preventDefault();void togglePresentation()}
      if(event.key.toLowerCase()==='r'){event.preventDefault();navigate(0)}
      if(event.code==='Space'&&!(event.target instanceof HTMLElement&&event.target.closest('button,summary,a'))){
        const play=root.current?.querySelector<HTMLButtonElement>('.play-button')
        if(play){event.preventDefault();play.click()}
      }
      if(event.key==='Escape'&&presentation&&!document.fullscreenElement)setPresentation(false)
    }
    window.addEventListener('keydown',key)
    return ()=>window.removeEventListener('keydown',key)
  })
  function renderInspector(){
    if(!inspection)return null
    if(inspection.kind==='runtime'){
      const {record,role}=inspection
      return record.kind==='reliability'
        ?<Inspector key={role+record.run.run_id} role={role} run={record.run} edit={data.coach} focus={record.focus}/>
        :<ConflictInspector key={role+record.run.run_id} role={role} run={record.run}/>
    }
    if(inspection.kind==='coach'){
      const {record}=inspection
      if(record==='logs'||record==='deployment'){
        const edit=record==='logs'?data.coach:data.recovery.deployment
        const [run]=record==='logs'?data.runs['recovery-logs-57']:data.recovery.examples['recovery-deployment-71']
        return <Inspector role="coach" run={run} edit={edit} focus=""/>
      }
      const rejected=record==='rejected'
      const call=rejected?data.recovery.rejection.call:data.conflictStory.edit.call
      return <div className="manual-inspector">
        <h2>{rejected?'Rejected proposal':'Coordinator amendment'}</h2>
        {rejected?<Rejected data={data}/>:<ConflictProposal edit={data.conflictStory.edit}/>}
        <Raw label="Exact Coach response" value={call.exact_response}/><Trace call={call}/>
      </div>
    }
    const topic=inspection.topic
    const [east]=data.conflictStory.runs['conflict-selection-03-r2']
    return <div className="manual-inspector technical-screen">
      <h2>{topic==='results'?'Independent evaluation details':'Recorded evidence'}</h2>
      {fidelity?<>
        {topic==='problem'&&<><NaturalFailure data={data} inspect={openRuntime}/><Defect data={data} inspect={openRuntime}/></>}
        {topic==='action'&&<>
          <details className="story-detail"><summary>First replacement and matched Logs replay</summary><Repair edit={data.coach}/><Selection data={data} inspect={openRuntime}/></details>
          <details className="story-detail"><summary>Rejected intermediate proposal</summary><Rejected data={data}/></details>
          <details className="story-detail"><summary>Deployment repair · FR06 and FR08</summary><Repair edit={data.recovery.deployment}/><Selection data={data} inspect={openRuntime} second/></details>
        </>}
        {topic==='results'&&<><Holdout data={data} inspect={openRuntime}/>
          <details className="story-detail"><summary>Recorded gate details</summary>
            <p>Minimum mean gain {rate(data.recovery.validation.gates.min_mean_gain)} and {data.recovery.validation.gates.min_improved_pairs} improved matched pairs.
              Maximum token ratio {fraction(data.recovery.validation.gates.max_token_ratio)} and latency ratio {fraction(data.recovery.validation.gates.max_latency_ratio)}.</p>
            <ul className="gate-summary">{data.recovery.validation.comparisons.map(c=><li key={c.id}>{c.id.replaceAll('_',' ')} · +{c.gain.toFixed(2)} points · {c.improvedPairs} improved pairs · {c.tokens.toFixed(3)}× tokens · {c.latency.toFixed(3)}× latency · {c.passed?'passed all frozen gates':'failed'}</li>)}</ul>
          </details></>}
      </>:<>
        {topic==='problem'&&<><ConflictRuntime data={data} run={east} inspect={(role,run)=>openAgent(role,{kind:'conflict',run})}/><ConflictFailure run={east} inspect={(role,run)=>openAgent(role,{kind:'conflict',run})}/></>}
        {topic==='action'&&<ConflictComparison data={data} inspect={(role,run)=>openAgent(role,{kind:'conflict',run})}/>}
        {topic==='results'&&<ConflictHoldout data={data}/>}
      </>}
      <a className="link scene-detail-link" href="#/results" onClick={()=>dialog.current?.close()}>Results &amp; authenticated traces <ArrowUpRight size={15}/></a>
    </div>
  }
  return <div className={'story simplified '+(presentation?'presenting':'')} ref={root}>
    <div className="story-toolbar"><span>{fidelity?'Evidence Fidelity':'Conflict Detection'} · Recorded demonstration</span>
      <div><button className="link" onClick={()=>navigate(4)}>Jump to results</button>
        <button className="link" onClick={()=>navigate(0)} title="Restart story (R)"><RotateCcw size={15}/> Restart</button>
        <button className="link" onClick={()=>void togglePresentation()}>{presentation?<Minimize2 size={16}/>:<Maximize2 size={16}/>}
          {presentation?'Exit presentation':'Present'}</button></div>
    </div>
    <nav className="story-progress" aria-label="Story stages">{stages.map((name,index)=><button key={name}
      aria-label={(index+1)+' '+name} onClick={()=>navigate(index)} aria-current={stage===index?'step':undefined} data-complete={index<stage}>
      <span>{index<stage?<Check size={12}/>:index+1}</span>{name}</button>)}</nav>
    <div className={'story-scene simple-scene scene-'+stage} key={stage}>
      <header className="scene-head"><h2 tabIndex={-1} ref={title}>{stages[stage]}</h2></header>
      {stage===0&&<Team roles={data.cases[useCase].roles}/>}
      {stage===1&&<MeetCoach/>}
      {stage===2&&<Problem data={data} useCase={useCase} choose={id=>{if(id!==useCase)choose(id,'problem')}} open={()=>openRecords('problem')}/>}
      {stage===3&&<Action data={data} useCase={useCase} inspectAgent={openAgent} inspectCoach={openCoach} openRecords={()=>openRecords('action')}/>}
      {stage===4&&<StoryResults data={data} fidelity={fidelity} details={()=>openRecords('results')}/>}
      {stage===5&&<Finish data={data} fidelity={fidelity} verify={verify}/>}
    </div>
    <footer className="story-footer">
      <button className="secondary" disabled={stage===0} onClick={()=>navigate(stage-1)}><ArrowLeft size={16}/> Previous</button>
      <span>Stage {stage+1} of 6</span>
      <button className="primary" onClick={()=>last?(fidelity?choose('conflict_detection'):verify()):navigate(stage+1)}>
        {last?(fidelity?'Conflict Detection':'Results & Verification'):'Continue'}<ArrowRight size={17}/></button>
    </footer>
    <dialog className="story-drawer" ref={dialog} aria-label="Recorded evidence details" onClose={()=>setInspection(undefined)}>
      <button className="icon close" aria-label="Close evidence" onClick={()=>dialog.current?.close()}><X size={18}/></button>
      {renderInspector()}
    </dialog>
  </div>
}
