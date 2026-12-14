import { ArrowRight, ArrowUpRight, Check, ChartNoAxesColumn, GitCompareArrows, ShieldCheck } from 'lucide-react'
import { ConflictResultCard } from './ConflictScenes'
import { fraction, type Evidence } from './evidence'

export function Results({data}:{data:Evidence}){
  const {recovery,conflictStory,verification}=data
  return <main className="results final-results">
    <div className="kicker"><i/> Recorded outcomes</div>
    <h1>Results &amp; Verification</h1>
    <p>Two communication tasks, tested on synthetic cases. The development, selection and independent evaluation results are shown in their own contexts.</p>
    <div className="results-grid">
      <article>
        <div className="result-heading"><ShieldCheck/><h2>Evidence Fidelity</h2></div>
        <p>The controller selected two successive improvements. The Logs edit repaired deliberate rounding, then the Deployment edit repaired a naturally occurring error.</p>
        <div className="result-generations"><span>Generation 0</span><ArrowRight/><span>Logs repaired</span><ArrowRight/><span>Deployment repaired</span></div>
        <p><b>Development:</b> {recovery.cycles.slice(0,4).map(c=>fraction(c.fidelity)).join(' → ')} and {fraction(recovery.cycles.at(-1)!.fidelity)} through Cycle 10. Cycles 4–10 reached the ceiling.</p>
        <div className="result-arms">
          {[['Defective',data.holdout.defective],['Original',data.holdout.original],['Recovered',data.holdout.recovered]].map(([label,score])=>
            <span key={String(label)}>{label}<b>{fraction(score as [number,number])}</b></span>)}
        </div>
        <p><b>Independent three-arm holdout:</b> all comparisons passed. Infrastructure still changed confidence from 71 to 0 in both FR11 repetitions.</p>
        <a className="link" href="#/studio/evidence_fidelity/validation">Open independent validation <ArrowUpRight/></a>
      </article>
      <article>
        <div className="result-heading"><GitCompareArrows/><h2>Conflict Detection</h2></div>
        <ConflictResultCard title="Selection" record={conflictStory.selection}/>
        <ConflictResultCard title="First holdout" record={conflictStory.first}/>
        <ConflictResultCard title="Follow-up holdout" record={conflictStory.followup}/>
        <a className="link" href="#/studio/conflict_detection/validation">Open both holdout outcomes <ArrowUpRight/></a>
      </article>
    </div>
    <div className="verification-results">
      <div className="result-heading"><ChartNoAxesColumn/><h2>CoreWeave Agent Lens</h2>
        <a className="link" href={data.projectUrl} target="_blank" rel="noreferrer">Open project <ArrowUpRight/></a></div>
      <p>CoreWeave provides inference and Agent Lens trace verification. HandoffForge’s local controller evaluates results, applies prompt edits, enforces safeguards and selects versions.</p>
      <h3>Combined flagship recovery and independent holdout usage</h3>
      <dl className="verified-usage">
        {[
          ['Provider attempts',verification.attempts],['Verified conversations',verification.conversations],
          ['Verified spans',verification.spans],['Tokens',verification.tokens],['Recorded inference cost','$'+verification.cost]
        ].map(([label,value])=><div key={label}><dt>{label}</dt><dd>{value.toLocaleString()}</dd></div>)}
      </dl>
      <div className="trace-links">{verification.links.map(link=><a target="_blank" rel="noreferrer" href={link.url} key={link.label}>
        <Check size={15}/><span>{link.label}{link.historical&&<small>Historical import</small>}</span><ArrowUpRight size={15}/>
      </a>)}</div>
      <p className="secondary-copy">Verified against saved authenticated readback receipts. The linked conversations may require Forge project access.</p>
    </div>
  </main>
}
