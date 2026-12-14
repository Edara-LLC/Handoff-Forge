import { useRef } from 'react'
import { ArrowRight, ArrowUpRight, Braces, ChevronRight, CircleAlert, GitCompareArrows, ListTree, ScanSearch, ShieldCheck, Sparkles, X } from 'lucide-react'
import { examples, fraction, journey, rate, type Evidence, type UseCase } from './evidence'

export function Mark(){
  return <svg viewBox="0 0 40 40" width="34" height="34" fill="currentColor" aria-hidden="true">
    <path d="m20 2 18 9.3-18 9.3L2 11.3zM2 16l18 9.3L38 16v6L20 31.3 2 22zM2 26.6l18 9.2 18-9.2v4L20 40 2 30.6z"/>
  </svg>
}

function HandoffPreview({data}:{data:Evidence}){
  const {role,id}=examples['natural-infrastructure']
  const [original,sent,received,final]=journey(data.runs['natural-infrastructure'][0],role,id)
  const values=[original,sent,received,final]
  const captions=['Source','Infrastructure','Coordinator receives','Final report']
  return <div className="handoff-preview">
    <div className="micro">Recorded monitoring handoff</div>
    <p>{original.claim}</p>
    <ol>{values.map((value,index)=><li key={value.id+captions[index]}>
      {index===1&&<span className="changed-tag"><CircleAlert size={12}/> First change</span>}
      <strong>{value.confidence}</strong><small>{captions[index]}</small>
      {index<3&&<ArrowRight className="preview-arrow" size={19}/>}
    </li>)}</ol>
    <div className="preview-question"><span><Braces size={21}/></span><div><strong>Coach</strong><p>A mistake is evidence for the next improvement.</p></div></div>
  </div>
}
type Props={data:Evidence; open:(id:UseCase)=>void}
export function Overview({data,open}:Props){
  const dialog=useRef<HTMLDialogElement>(null)
  const {holdout,conflict}=data
  return <main className="home">
    <section className="hero">
      <div className="intro">
        <div className="kicker"><i/> Multi-agent communication</div>
        <h1>When agents miscommunicate,<br/><span>what can they learn?</span></h1>
        <p>Watch a monitoring report lose a confidence value. Then follow a Coach as it proposes a fix for a separate handoff mistake and the system tests whether it works.</p>
        <div className="actions"><button className="primary" onClick={()=>open('evidence_fidelity')}>Start demonstration <ArrowRight size={17}/></button>
          <button className="secondary" onClick={()=>dialog.current?.showModal()}><ListTree size={17}/> How it works</button></div>
      </div>
      <HandoffPreview data={data}/>
    </section>
    <section className="use-section">
      <h2>Use cases</h2>
      <div className="use-grid">
        <button className="use-card main-case" onClick={()=>open('evidence_fidelity')}>
          <span className="card-title"><span className="tile-icon"><ShieldCheck/></span><strong>Evidence Fidelity</strong><small>Flagship</small><ArrowUpRight className="jump"/></span>
          <span className="card-desc">Track claims, confidence and uncertainty across agent handoffs.</span>
          <span className="measure"><b>{rate(holdout.recovered)}</b><span>{fraction(holdout.recovered)} records preserved<br/>Independent holdout</span></span>
          <span className="segments" aria-hidden="true">{Array.from({length:holdout.recovered[1]},(_,i)=><i key={i} className={i>=holdout.recovered[0]?'missing':''}/>)}</span>
          <span className="bottom-label">Recovered protocol <span>Inspect handoffs <ChevronRight/></span></span>
        </button>
        <button className="use-card conflict-card" onClick={()=>open('conflict_detection')}>
          <span className="card-title"><span className="tile-icon"><GitCompareArrows/></span><strong>Conflict Detection</strong><ArrowUpRight className="jump"/></span>
          <span className="card-desc">Find disagreements between comparable observations.</span>
          <span className="measure"><b>{conflict.parent.toFixed(2)}% <ArrowRight/> {conflict.candidate.toFixed(2)}%</b></span>
          <span className="measure-note">Selection fidelity · Independent validation remains open</span>
          <span className="bottom-label">Selection benchmark <span>Watch the story <ChevronRight/></span></span>
        </button>
      </div>
    </section>
    <dialog ref={dialog} aria-labelledby="loop-title">
      <button className="icon close" aria-label="Close" onClick={()=>dialog.current?.close()}><X/></button>
      <h2 id="loop-title">How HandoffForge works</h2>
      {[[ScanSearch,'Trace the handoff','Three specialists receive separate records. The Coordinator sees their reports. The harness compares every handoff with its input.'],
        [Sparkles,'Propose a change','A separate Coach selects an observed discrepancy and proposes a targeted instruction edit.'],
        [Braces,'Test both protocols','The controller checks the edit, then runs the parent and candidate on the same selection cases.'],
        [ShieldCheck,'Keep measured gains','Only improvements that clear the gain, regression and efficiency checks become the next parent. A separate holdout tests generalization.']
      ].map(([Icon,title,body])=><div className="how" key={String(title)}><Icon/><div><strong>{String(title)}</strong><p>{String(body)}</p></div></div>)}
    </dialog>
  </main>
}
