import { act,fireEvent,render,screen,within } from '@testing-library/react'
import { describe,expect,it,vi,afterEach } from 'vitest'
import { readArchive, verifyPair } from '../studio/archive.server'
import { deliveries, recordedReportPreview } from '../studio/CommunicationGraph'
import { callFor, journey, sources } from '../studio/evidence'
import { Overview } from '../studio/Overview'
import { Results } from '../studio/Results'
import { Studio } from '../studio/Studio'

const evidence=readArchive()
const [natural]=evidence.runs['natural-infrastructure']
const [before,after]=evidence.runs['recovery-logs-57']
const [east,eastChild]=evidence.conflictStory.runs['conflict-selection-03-r2']
const show=(active:'evidence_fidelity'|'conflict_detection'='evidence_fidelity')=>render(<Studio active={active} data={evidence} open={vi.fn()}/>)
const button=(name:string|RegExp)=>screen.getByRole('button',{name})
const click=(name:string|RegExp)=>fireEvent.click(button(name))
const next=()=>click(/^Continue/)
const stage=(index:number,label:string)=>fireEvent.click(within(screen.getByRole('navigation',{name:'Story stages'})).getByRole('button',{name:index+' '+label}))
afterEach(()=>vi.useRealTimers())

describe('verified local evidence',()=>{
  it('keeps the submission archive at aggregate holdout disclosure',()=>{
    const runs=Object.values(evidence.recovery.holdouts).flat()
    expect(runs).toHaveLength(0)
    expect(JSON.stringify(evidence)).not.toMatch(/scoring_references|case_checks|coach_diagnostics|OPENROUTER_API_KEY|WANDB_API_KEY|Bearer /)
    expect(evidence.holdout).toMatchObject({recovered:[46,48],original:[43,48],defective:[34,48],passed:true})
  })
  it('preserves raw messages, specialist scope, Coordinator receipt and Forge checks in both benchmarks',()=>{
    for(const r of [natural,before,after,east,eastChild]){
      expect(r.calls).toHaveLength(4)
      for(const c of r.calls){
        expect(JSON.parse(c.exact_response)).toEqual(c.parsed_response)
        expect(c.forge?.trace_check.messages_usage_timestamps_and_ids_match).toBe(true)
        const coordinator=r.calls.find(c=>c.role==='coordinator')!
        if(c.role!=='coordinator') expect(c.parsed_response).toEqual(coordinator.payload.reports?.[c.role])
      }
    }
    expect(callFor(east,'coordinator').parsed_response.conflicts?.[0].second).toBe('M1”, ')
    expect(callFor(east,'coordinator').exact_response).toContain('"M1”, "')
  })
  it('reads Coordinator intake separately, preserving zero and null',()=>{
    expect(journey(natural,'infrastructure','R02-I2').map(f=>f.confidence)).toEqual([80,0,0,0])
    expect(sources(natural,'coordinator').find(f=>f.id==='R02-I1')?.confidence).toBeNull()
    expect(callFor(natural,'coordinator').payload.observations).toBeUndefined()
    expect(evidence.natural).toEqual({local:[25,25],joint:[24,25]})
  })
  it('summarizes every specialist report from the recorded output',()=>{
    const {run}=evidence.recovery.defects[0]
    const reliability=[
      ['logs','FR01-L1','Suspected queue lag','Confidence 70/100'],
      ['deployment','FR01-D2','Conditional rollback','Confidence 0/100'],
      ['infrastructure','FR01-I1','Queue depth > 18,000','Confidence not supplied']
    ] as const
    for(const [role,id,summary,meta] of reliability){
      const report=callFor(run,role)
      const original=report.payload.observations!.find(fact=>fact.id===id)
      const preview=recordedReportPreview(report.parsed_response.facts,original)
      expect(preview).toMatchObject({summary,meta,remaining:1})
      for(const fact of report.parsed_response.facts) expect(preview.details).toContain(fact.claim)
    }
    for(const [role,id,summary] of [['logs','L1','humidity · 38%'],['deployment','D1','humidity · 38%'],['database','M1','humidity · 42%']] as const){
      const report=callFor(east,role)
      expect(recordedReportPreview(report.parsed_response.facts,report.payload.observations![0])).toMatchObject({summary,meta:id})
    }
  })
  it('rejects unmatched repetitions, cases, splits, evidence or inference configurations',()=>{
    expect(()=>verifyPair(before,after)).not.toThrow()
    for(const change of [{repetition:2},{case_id:'wrong'}, {split:'development' as const},{source_records:{}},{calls:[]}])
      expect(()=>verifyPair(before,{...after,...change})).toThrow()
  })
  it('binds both selected edits to their actual next parent and keeps a rejected edit uncompiled',()=>{
    const {coach,recovery}=evidence
    expect(coach.selection).toEqual({parent:[32,48],candidate:[42,48]})
    expect(recovery.deployment.selection).toEqual({parent:[42,48],candidate:[46,48]})
    expect(coach.nextCycle.parent).toBe(coach.version_diff.candidate_fingerprint)
    expect(recovery.deployment.nextCycle.parent).toBe(recovery.deployment.version_diff.candidate_fingerprint)
    expect(recovery.rejection).toMatchObject({role:'deployment',candidate:null,comparison:null,retained:coach.nextCycle.parent})
    expect(recovery.cycles.slice(3).every(c=>c.decision==='development_ceiling')).toBe(true)
    expect(coach.version_diff.unified_diff).toContain('-'+coach.proposal.target)
  })
  it('keeps held-out conflict verdicts and independent reliability comparisons distinct',()=>{
    expect(evidence.conflictStory.selection.passed).toBe(true)
    expect(evidence.conflictStory.first).toMatchObject({passed:false,failures:4})
    expect(evidence.conflictStory.followup).toMatchObject({passed:null,minimum:2})
    expect(evidence.recovery.validation.arms.recovered).toEqual({primary:[46,48],confidence:[16,18],qualification:[38,38]})
    expect(evidence.verification).toMatchObject({attempts:387,conversations:99,spans:774,tokens:229489,cost:'0.16293719'})
  })
})

describe('competition experience',()=>{
  beforeEachBrowserDialog()
  it('starts the flagship story from Overview',()=>{
    const open=vi.fn()
    render(<Overview data={evidence} open={open}/>)
    click('Start demonstration')
    expect(open).toHaveBeenCalledWith('evidence_fidelity')
    expect(screen.getByText('95.83%')).toBeInTheDocument()
  })
  it('offers exactly six stages and moves technical details behind optional inspection',()=>{
    show()
    const nav=screen.getByRole('navigation',{name:'Story stages'})
    expect(within(nav).getAllByRole('button')).toHaveLength(6)
    expect(screen.getByRole('heading',{name:'Meet the Agents'})).toBeInTheDocument()
    expect(screen.queryByText('17/24')).not.toBeInTheDocument()
    next()
    expect(screen.getByRole('heading',{name:'Meet the Coach'})).toBeInTheDocument()
    next()
    expect(screen.getByText(/69% is the estimated share of the memory limit/)).toBeInTheDocument()
    expect(screen.getByRole('heading',{name:'The problem in the original handoff'})).toBeInTheDocument()
    const handoff=within(screen.getByRole('list',{name:'Recorded confidence at each step'})).getAllByRole('listitem')
    expect(handoff[0]).toHaveTextContent(/Infrastructure received80\/100/)
    expect(handoff[1]).toHaveTextContent(/Infrastructure sent0\/100The error starts here/)
    expect(handoff[2]).toHaveTextContent(/Coordinator reported0\/100Copied the 0 it received/)
    expect(screen.getByText(/The evaluator compares saved messages/)).toBeInTheDocument()
    expect(screen.getByText(/The Coach chose this error and asked Infrastructure/)).toBeInTheDocument()
    expect(screen.getByText(/The controller compared both versions on the same cases/)).toBeInTheDocument()
    expect(screen.getByText(/both versions preserved every record/)).toBeInTheDocument()
    fireEvent.click(screen.getByText(/Separate controlled experiment.*why 67 became 70/))
    expect(screen.getByText(/The source assigned 67 out of 100/)).toBeVisible()
    next()
    const graph=screen.getByLabelText('Communication graph')
    click('Coach · Logs')
    expect(screen.getByText('67 → 70')).toBeInTheDocument()
    click('Next event')
    expect(screen.getByText('Pass confidence unchanged')).toBeInTheDocument()
    click('Next event')
    expect(screen.getByText('32/48')).toBeInTheDocument()
    expect(screen.getByText('42/48')).toBeInTheDocument()
    click('Rejected edit')
    expect(screen.getByText(/No candidate was compiled or tested/)).toBeInTheDocument()
    click('Coach · Deployment')
    click('Next event')
    click('Next event')
    expect(screen.getByText('46/48')).toBeInTheDocument()
    expect(screen.getByLabelText('Current generation 2')).toBeInTheDocument()
    expect(screen.getByLabelText('Communication graph')).toBe(graph)
    next()
    expect(screen.getByLabelText('Ten-cycle development progression').querySelectorAll('button')).toHaveLength(10)
    expect(screen.getByText('All three frozen comparisons passed.')).toBeInTheDocument()
    next()
    expect(screen.getByText('Self-repair followed by recursive self-improvement')).toBeInTheDocument()
  })
  it('replays all specialist deliveries in recorded order and allows pause, resume and direct steps',()=>{
    vi.useFakeTimers()
    show()
    stage(4,'HandoffForge in Action')
    expect(screen.getByText('development-FR01')).toBeInTheDocument()
    expect(button('Inspect Logs input')).toHaveTextContent('67/100 confidence')
    expect(button('Inspect Deployment input')).toHaveTextContent('74/100 confidence')
    expect(button('Inspect Infrastructure input')).toHaveTextContent('Queue depth > 18,000')
    expect(button('Inspect Infrastructure input')).toHaveTextContent('Confidence not supplied')
    expect(screen.getAllByRole('button',{name:/Inspect .* input/})).toHaveLength(3)
    expect(deliveries(natural).map(h=>h.role)).toEqual(['logs','deployment','infrastructure'])
    click('Play replay')
    act(()=>vi.advanceTimersByTime(2200))
    act(()=>vi.advanceTimersByTime(2200))
    expect(screen.getByText('Logs sends its saved report.')).toBeInTheDocument()
    click('Pause replay')
    act(()=>vi.advanceTimersByTime(4400))
    expect(screen.getByText('Logs sends its saved report.')).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Playback speed'),{target:{value:'2'}})
    click('Play replay')
    act(()=>vi.advanceTimersByTime(1100))
    expect(screen.getByText('Deployment sends its saved report.')).toBeInTheDocument()
    click('Next event')
    expect(screen.getByText('Infrastructure sends its saved report.')).toBeInTheDocument()
    click('Next event')
    expect(screen.getByText('The Coordinator has the three specialist reports.')).toBeInTheDocument()
    expect(button('Inspect Logs input')).toHaveTextContent('67/100 confidence')
    const coordinator=button('Inspect Coordinator')
    expect(coordinator.closest('.react-flow__node')).toHaveStyle({pointerEvents:'all'})
    fireEvent.click(coordinator)
    expect(screen.getByText('Received records')).toBeInTheDocument()
  })
  it('keeps matched source observations stable when replaying the improved Evidence Fidelity protocol',()=>{
    show()
    stage(4,'HandoffForge in Action')
    click('Coach · Logs')
    click('Next event')
    click('Next event')
    const original=button('Inspect Logs input').textContent
    expect(button('Inspect Logs input')).toHaveTextContent('57/100 confidence')
    click('Logs repair')
    for(let step=0;step<5;step++) click('Next event')
    expect(button('Inspect Logs input')).toHaveTextContent(original!)
  })
  it('uses the same six stages for Conflict Detection and shows both holdout limitations',()=>{
    show('conflict_detection')
    expect(screen.getByRole('heading',{name:'Database Agent'})).toBeInTheDocument()
    stage(3,'Use Case and Problem')
    expect(screen.getByText(/These percentages measure humidity/)).toBeInTheDocument()
    expect(screen.getByText(/mistyped the Database reading’s ID/)).toBeInTheDocument()
    stage(4,'HandoffForge in Action')
    expect(deliveries(east).map(h=>h.role)).toEqual(['logs','deployment','database'])
    expect(button('Inspect Database Agent')).toBeInTheDocument()
    click('Reporting mistake')
    const source=()=>button('Inspect Database input')
    const original=source().textContent
    expect(source()).toHaveTextContent(/M1humidity · 42%occupancy confirmed/)
    expect(screen.getByText('Coordinator sent')).toBeInTheDocument()
    click('Coach · Coordinator')
    click('Next event')
    expect(screen.getByText('One record per source pair')).toBeInTheDocument()
    click('Controller test')
    expect(screen.getByText('99.22%')).toBeInTheDocument()
    click('Improved handoffs')
    for(let step=0;step<5;step++) click('Next event')
    expect(source()).toHaveTextContent(original!)
    next()
    expect(screen.getByText(/Failed 4 case-level regression checks/)).toBeInTheDocument()
    expect(screen.getByText(/No official verdict/)).toBeInTheDocument()
  })
  it('can jump to results, navigate with keyboard and restart',()=>{
    show()
    click('Jump to results')
    expect(screen.getByRole('heading',{name:'Independent three-arm holdout'})).toBeInTheDocument()
    fireEvent.keyDown(document.body,{key:'ArrowLeft'})
    expect(screen.getByRole('heading',{name:'HandoffForge in Action'})).toBeInTheDocument()
    fireEvent.keyDown(document.body,{key:'ArrowRight',shiftKey:true})
    expect(screen.getByRole('heading',{name:'HandoffForge in Action'})).toBeInTheDocument()
    fireEvent.keyDown(document.body,{key:'r'})
    expect(screen.getByRole('heading',{name:'Meet the Agents'})).toBeInTheDocument()
  })

  it('links to authenticated traces and both holdout limitations from Results',()=>{
    render(<Results data={evidence}/>)
    const link=screen.getByRole('link',{name:/Rejected Cycle 2 Coach proposal/})
    expect(link.getAttribute('href')).toContain('/conversations/')
    expect(screen.getByText('No official verdict')).toBeInTheDocument()
    expect(screen.getByText('$0.16293719')).toBeInTheDocument()
  })
})

function beforeEachBrowserDialog(){
  if(!HTMLDialogElement.prototype.showModal){
    HTMLDialogElement.prototype.showModal=function(){this.setAttribute('open','')}
    HTMLDialogElement.prototype.close=function(){this.removeAttribute('open')}
  }
}

