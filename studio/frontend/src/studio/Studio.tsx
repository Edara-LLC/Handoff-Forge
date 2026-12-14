import { useState } from 'react'
import { ChevronDown, Film, GitCompareArrows, History, ShieldCheck } from 'lucide-react'
import { Runtime } from './Runtime'
import { Inspector } from './Inspector'
import { Story } from './Story'
import { examples, type Agent, type Evidence, type Example, type UseCase } from './evidence'

function Recordings({data}:{data:Evidence}){
  const [example,setExample]=useState<Example>('natural-infrastructure')
  const [after,setAfter]=useState(false)
  const {role,id}=examples[example]
  const [selection,setSelection]=useState<Agent>()
  const run=data.runs[example][after?1:0]
  const selected=selection??role
  return <>
    <div className="recording-toolbar compact-choices">
      <label>Historical example <select aria-label="Historical example" value={example} onChange={e=>{
        setAfter(false);setSelection(undefined);setExample(e.target.value as Example)
      }}>{Object.entries(examples).map(([id,item])=><option value={id} key={id}>{item.title}</option>)}</select></label>
      {data.runs[example].length>1&&<><button aria-pressed={!after} onClick={()=>setAfter(false)}>Before</button>
        <button aria-pressed={after} onClick={()=>setAfter(true)}>After</button>
        <button onClick={()=>setSelection('coach')}>Inspect edit</button></>}
    </div>
    <div className="workspace archive-workspace">
      <div className="canvas-panel">
        <Runtime key={example+run.arm} roles={data.cases.evidence_fidelity.roles} run={run} inspect={setSelection} selected={selected} startComplete/>
      </div>
      <Inspector key={run.experiment_id+run.run_id+selected} role={selected} run={run} edit={data.coach} focus={id}/>
    </div>
  </>
}
export function Studio({data,active,open,initialStage=0}:{
  data:Evidence;active:UseCase;open:(id:UseCase,anchor?:'problem'|'validation')=>void;initialStage?:number
}){
  const [browse,setBrowse]=useState(false)
  const fidelity=active==='evidence_fidelity'
  const Icon=fidelity?ShieldCheck:GitCompareArrows
  return <main className="studio">
    <div className="studio-head">
      <h1>Agent Studio</h1>
      <label className="picker"><Icon size={16}/>
        <select aria-label="Use case" value={active} onChange={e=>open(e.target.value as UseCase)}>
          {(['evidence_fidelity','conflict_detection'] as const).map(id=><option key={id} value={id}>{data.cases[id].title}</option>)}
        </select><ChevronDown size={15}/>
      </label>
      {fidelity&&<button className="link browse-records" onClick={()=>setBrowse(!browse)}>{browse?<Film size={16}/>:<History size={16}/>}
        {browse?'Return to story':'Browse recordings'}</button>}
    </div>
    {fidelity&&browse?<Recordings data={data}/>:<Story data={data} useCase={active} initialStage={initialStage} choose={open}/>}
  </main>
}
