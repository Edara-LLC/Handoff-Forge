// Node-only adapter. The reviewed archive is never imported into the browser build.
import { existsSync, readFileSync } from 'node:fs'
import { createHash } from 'node:crypto'
import { deepStrictEqual as same, ok } from 'node:assert'
import { resolve } from 'node:path'
import {
  callFor, journey, type Call, type CallInfo, type ConflictFact, type ConflictMetric,
  type Cycle, type Edit, type Evidence, type Fact, type HoldoutArm, type Observation, type Ratio, type Role, type Run
} from './evidence.ts'

type RuntimeHandoff<F extends Fact> = Run<F>['handoffs'][number] & {
  payload:Call<F>['payload'];output:Call<F>['parsed_response']
}
type RawRun<F extends Fact> = Omit<Run<F>,'handoffs'> & { handoffs: RuntimeHandoff<F>[] }
type Proposal = Pick<Edit,'operation'|'admission'|'decision'> & {
  experiment_id:string
  cycle:number
  candidate_fingerprint:string|null
  selected_fingerprint:string
  decision_reasons:string[]
  comparison:object|null
  version_diff:Edit['version_diff']|null
  call:CallInfo & { parsed_response:{
    decision?:Edit['proposal'];append?:string;weakness?:string;role?:Role;evidence_ids?:string[]
  } }
  selected_examples:{
    id:string;role:Role;issues?:Edit['observations'];kind:string;available?:ConflictFact[]
  }[]
}
type Progress = Cycle & {
  selection:{parent:{primary:Ratio};candidate:{primary:Ratio}}
  decision_reasons:string[]
  frozen_gates:{passed:boolean;primary_mean_paired_gain:number;pair_deltas:Record<string,number[]>}
}
type ConflictCounts = {correct_conflicts:Ratio;missed_conflicts:number;inconsistent_conflicts:number;end_to_end_facts:Ratio}
type NativeConflictArm = {mean_primary_score_pct:number;metrics:ConflictCounts}
type FollowupArm = {primary_mean:number;end_to_end_conflicts:Ratio;missed_conflicts:number;inconsistent_conflicts:number;end_to_end_exact:Ratio;false_conflicts:number}
type ArmPair<T> = {parent:T;candidate:T}
type HoldoutComparison = {
  confidence_discrepancies:{injected_signature:{restored:number};outside_signature:{restored:number}}
  saved_comparison:{
    passed_every_holdout_gate:boolean;aggregate_primary_delta:number
    thresholds:Evidence['recovery']['validation']['gates']
    regression_and_efficiency_checks:{pair_deltas:Record<string,number[]>;cost_ratios:{tokens:number;seconds:number}}
  }
}
type Usage = {
  attempts:number;authenticated_conversations_in_index:number;authenticated_spans_in_index:number
  tokens:{total_tokens:number};reported_cost_usd:string
}
type Archive = {
  schema_version:Evidence['schema_version']
  project:{forge_project_url:string}
  use_cases:Evidence['cases']
  examples:{id:string;replays:RawRun<Fact>[]}[]
  coach_proposals:Proposal[]
  usage_by_experiment:Record<string,Usage>
  results:{
    evidence_natural_baseline:{scores:{stage_metrics:{coordinator:{uncertainty:Ratio};end_to_end:{uncertainty:Ratio}}}}
    evidence_recovery:{progression:Progress[]}
    evidence_three_arm_holdout:{
      summary:{arms:Record<HoldoutArm,{primary:Ratio;confidence:{end_to_end_preservation:Ratio};qualification_preservation:Ratio}>}
      comparisons:Record<string,HoldoutComparison>
    }
    conflict_original_holdout:{records:{
      comparison:{passed:boolean;primary_mean_paired_gain:number;reasons:string[]}
      arms:ArmPair<NativeConflictArm>
      selection_reference:{
        primary_score_pct:ArmPair<number>;measurement_counts:ArmPair<ConflictCounts>
        paired_gain_percentage_points:number;passed_frozen_gates:boolean
      }
    }}
    conflict_selected:{cycle_decisions:{cycle:number;selected:string}[]}
    conflict_followup:{
      official:{verdict:null;type:string;message:string}
      descriptive:{aggregate_gain:number}
      arms:ArmPair<FollowupArm>
    }
  }
}

function callInfo({attempt_id,provider,token_usage,exact_response,source,forge}:CallInfo){
  return {attempt_id,provider,token_usage,exact_response,source,forge}
}

function pickRun<F extends Fact>(raw:RawRun<F>,roles:Role[],split:Run<F>['split']):Run<F>{
  const {experiment_id,experiment_fingerprint,run_id,protocol_fingerprint,case_id,cycle,arm,repetition,source_records,discrepancies,context,source}=raw
  same(raw.split,split)
  same(raw.calls.map(c=>c.role),roles)
  const calls=raw.calls.map(c=>{
    const {role,request_messages,request_model,payload,parsed_response}=c
    const handoff=raw.handoffs.find(h=>h.role===role)!
    same(JSON.parse(c.exact_response),parsed_response)
    same(JSON.parse(request_messages.find(m=>m.role==='user')!.content),payload)
    same(handoff.payload,payload)
    same(handoff.output,parsed_response)
    if(role!=='coordinator'){
      same(source_records[role],payload.observations)
      same(callFor(raw,'coordinator').payload.reports?.[role],parsed_response)
    }
    return {...callInfo(c),role,request_messages,request_model,payload,parsed_response}
  })
  const handoffs=raw.handoffs.map(({role,dispatched_at,completed_at})=>({role,dispatched_at,completed_at}))
  // Local holdout playback shows dispatched messages and recorded output, with scores kept at aggregate level.
  return {experiment_id,experiment_fingerprint,run_id,protocol_fingerprint,case_id,cycle,split,arm,repetition,
    source_records,calls,handoffs,context,source,discrepancies:split==='holdout'?{}:discrepancies,metrics:split==='holdout'?null:raw.metrics}
}

export function verifyPair<F extends Fact>(parent:Run<F>,candidate:Run<F>){
  same([parent.arm,candidate.arm],['parent','candidate'])
  verifyMatch(parent,candidate)
}
function verifyMatch<F extends Fact>(first:Run<F>,other:Run<F>){
  for(const field of ['experiment_id','experiment_fingerprint','case_id','cycle','split','repetition','context','source_records'] as const)
    same(first[field],other[field])
  const config=(r:Run<F>)=>r.calls.map(c=>[c.role,c.request_model,c.provider.response_model,c.provider.route_requested,c.provider.underlying_provider])
  same(config(first),config(other))
}
function decision(proposal:Proposal){
  const parsed=proposal.call.parsed_response
  same(JSON.parse(proposal.call.exact_response),parsed)
  return parsed.decision!
}
function verifiedDiff<F extends Fact>(edit:Proposal,matched:Run<F>[]):Edit['version_diff']{
  const diff=edit.version_diff!
  const [parent,candidate]=matched
  same(edit.candidate_fingerprint,candidate.protocol_fingerprint)
  same(edit.selected_fingerprint,candidate.protocol_fingerprint)
  same(matched.map(r=>callFor(r,diff.role).request_messages.find(m=>m.role==='system')!.content),[diff.before,diff.after])
  return {...diff,parent_fingerprint:parent.protocol_fingerprint,candidate_fingerprint:candidate.protocol_fingerprint}
}
function conflictMetric(percent:number,counts:ConflictCounts):ConflictMetric{
  return {percent,correct:counts.correct_conflicts,missed:counts.missed_conflicts,inconsistent:counts.inconsistent_conflicts,facts:counts.end_to_end_facts}
}
function followupMetric(arm:FollowupArm):ConflictMetric{
  return {percent:arm.primary_mean*100,correct:arm.end_to_end_conflicts,missed:arm.missed_conflicts,
    inconsistent:arm.inconsistent_conflicts,facts:arm.end_to_end_exact,falseConflicts:arm.false_conflicts}
}

export function readArchive():Evidence{
  const demoPath=resolve(process.cwd(),'../../presentation-handoff/DEMO_EVIDENCE.json')
  if(existsSync(demoPath)){
    const demo=readFileSync(demoPath)
    same(createHash('sha256').update(demo).digest('hex'),'402035847269759aab2fdefc93b9aff8660d5ae6e5ea98ce226fe05634867839')
    const evidence=JSON.parse(demo.toString('utf8')) as Evidence
    same(evidence.schema_version,'handoffforge-presentation-1')
    return evidence
  }
  const bytes=readFileSync(resolve(process.cwd(),'../../presentation-handoff/FRONTEND_EVIDENCE_DATA.json'))
  same(createHash('sha256').update(bytes).digest('hex'),'3a57090b1d42d7b2e65c4ce7424c6efea2b8d173dbe3c8db94cf205070284d5f')
  const {schema_version,project,use_cases,examples,coach_proposals,results,usage_by_experiment}=JSON.parse(bytes.toString('utf8')) as Archive
  same(schema_version,'handoffforge-presentation-1')
  function group<F extends Fact>(id:string,kind:keyof Evidence['cases'],split:Run['split']){
    const raw=examples.find(group=>group.id===id)!.replays as RawRun<F>[]
    const picked=raw.map(run=>pickRun(run,use_cases[kind].roles,split))
    if(split==='selection') verifyPair(picked[0],picked[1])
    if(split==='holdout') for(const other of picked.slice(1)) verifyMatch(picked[0],other)
    return picked
  }
  const reliability=(id:string,split:Run['split'])=>group<Observation>(id,'evidence_fidelity',split)
  const conflictGroup=(id:string)=>group<ConflictFact>(id,'conflict_detection','selection')
  const natural=reliability('natural-infrastructure','development')
  const logs=reliability('recovery-logs-57','selection')
  const deployment71=reliability('recovery-deployment-71','selection')
  const deployment76=reliability('recovery-deployment-76','selection')
  const holdouts={
    'holdout-FR09-r1':reliability('holdout-FR09-r1','holdout'),
    'holdout-FR12-r2':reliability('holdout-FR12-r2','holdout'),
    'holdout-FR11-r1':reliability('holdout-FR11-r1','holdout'),
    'holdout-FR11-r2':reliability('holdout-FR11-r2','holdout')
  }
  const defects=[1,2,3,4].map((i)=>{
    const [run]=reliability('fault-baseline-'+i,'development')
    const id='FR0'+i+'-L1'
    journey(run,'logs',id)
    return {run,id}
  })
  const east=conflictGroup('conflict-selection-03-r2')
  const maple=conflictGroup('conflict-selection-04-r2')
  const {progression}=results.evidence_recovery
  const cycles=progression.map(({cycle,fidelity,explicit_confidence,parent,selected,decision})=>({cycle,fidelity,explicit_confidence,parent,selected,decision}))
  const recoveryProposal=(cycle:number)=>coach_proposals.find(p=>p.experiment_id===logs[0].experiment_id&&p.cycle===cycle)!
  function recoveryEdit(matched:Run[]):Edit{
    const [parent,candidate]=matched
    const edit=recoveryProposal(parent.cycle)
    const stage=progression.find(s=>s.cycle===parent.cycle)!
    const next=progression.find(s=>s.cycle===parent.cycle+1)!
    same([stage.parent,stage.selected,next.parent],[parent.protocol_fingerprint,candidate.protocol_fingerprint,candidate.protocol_fingerprint])
    const version_diff=verifiedDiff(edit,matched)
    const proposal=decision(edit)
    const discrepancy=edit.selected_examples.find(example=>example.id===proposal.failure_ref)!
    same(discrepancy.role,version_diff.role)
    const observations=discrepancy.issues!.map(({source_id,available,sent})=>({source_id,available,sent}))
    const cases=Object.values(stage.frozen_gates.pair_deltas)
    const deltas=cases.flat()
    return {operation:edit.operation,admission:edit.admission,decision:edit.decision,version_diff,call:callInfo(edit.call),
      proposal,observations,trial:{cases:cases.length,pairs:deltas.length,improvedPairs:deltas.filter(d=>d>0).length,
        passed:stage.frozen_gates.passed,gain:stage.frozen_gates.primary_mean_paired_gain*100},
      nextCycle:{cycle:next.cycle,parent:next.parent,decision:next.decision,reason:next.decision_reasons[0]},
      selection:{parent:stage.selection.parent.primary,candidate:stage.selection.candidate.primary}}
  }
  const coach=recoveryEdit(logs)
  const deployment=recoveryEdit(deployment71)
  same(verifiedDiff(recoveryProposal(3),deployment76),deployment.version_diff)
  const rejected=recoveryProposal(2)
  same([rejected.admission,rejected.version_diff,rejected.candidate_fingerprint,rejected.comparison],['rejected',null,null,null])
  const rejectedProposal=decision(rejected)
  const rejectedRole=rejected.selected_examples.find(example=>example.id===rejectedProposal.failure_ref)!.role
  same(rejected.selected_fingerprint,coach.version_diff.candidate_fingerprint)
  const conflictCoach=coach_proposals.find(p=>p.experiment_id===east[0].experiment_id&&p.cycle===2)!
  const conflictResponse=conflictCoach.call.parsed_response
  same(JSON.parse(conflictCoach.call.exact_response),conflictResponse)
  const conflictDiff=verifiedDiff(conflictCoach,east)
  same(conflictDiff,verifiedDiff(conflictCoach,maple))
  const conflictObservations=conflictCoach.selected_examples.filter(e=>conflictResponse.evidence_ids!.includes(e.id))
    .map(({id,kind,available})=>({id,kind,available:available!}))
  const {coordinator,end_to_end}=results.evidence_natural_baseline.scores.stage_metrics
  const {summary,comparisons}=results.evidence_three_arm_holdout
  const {recovered,original,defective}=summary.arms
  ok(Object.keys(comparisons).length===3)
  const recoveredCompare=comparisons.recovered_vs_original
  const preserved=(arm:typeof recovered)=>({primary:arm.primary,confidence:arm.confidence.end_to_end_preservation,qualification:arm.qualification_preservation})
  const originalConflict=results.conflict_original_holdout.records
  const sel=originalConflict.selection_reference
  const followup=results.conflict_followup
  const usage=[usage_by_experiment[logs[0].experiment_id],usage_by_experiment[holdouts['holdout-FR09-r1'][0].experiment_id]]
  const sum=(value:(u:Usage)=>number)=>usage.reduce((total,row)=>total+value(row),0)
  const links:{label:string;url:string;historical:boolean}[]=[]
  const link=(label:string,call:CallInfo)=>{
    ok(call.forge?.trace_check.messages_usage_timestamps_and_ids_match)
    links.push({label,url:call.forge.url,historical:call.forge.conversation_id.includes('historical-import')})
  }
  link('Original Infrastructure failure',callFor(natural[0],'infrastructure'))
  link('Selected Logs Coach proposal',coach.call)
  link('Rejected Cycle 2 Coach proposal',rejected.call)
  link('Selected Deployment Coach proposal',deployment.call)
  link('Conflict Detection Coach intervention',conflictCoach.call)
  for(const [title,runs] of [['Logs matched',logs],['Deployment FR06 matched',deployment71],['Deployment FR08 matched',deployment76],['East lobby matched',east]] as const){
    link(title+' · before',runs[0].calls[0])
    link(title+' · after',runs[1].calls[0])
  }
  for(const run of holdouts['holdout-FR09-r1']) link('Independent three-arm holdout · '+run.arm,run.calls[0])
  const basic=({title,roles}:Evidence['cases']['evidence_fidelity'])=>({title,roles})
  return {
    schema_version,projectUrl:project.forge_project_url,
    cases:{evidence_fidelity:basic(use_cases.evidence_fidelity),conflict_detection:basic(use_cases.conflict_detection)},
    runs:{'natural-infrastructure':natural,'recovery-logs-57':logs},coach,
    natural:{local:coordinator.uncertainty,joint:end_to_end.uncertainty},
    holdout:{recovered:recovered.primary,original:original.primary,defective:defective.primary,
      passed:Object.values(comparisons).every(c=>c.saved_comparison.passed_every_holdout_gate)},
    conflict:{...sel.primary_score_pct,firstPassed:originalConflict.comparison.passed,followup:followup.official.verdict},
    recovery:{defects,cycles,
      rejection:{role:rejectedRole,operation:rejected.operation,call:callInfo(rejected.call),proposal:rejectedProposal,
        reason:rejected.decision_reasons[0],retained:rejected.selected_fingerprint,candidate:null,comparison:null},
      deployment,examples:{'recovery-deployment-71':deployment71,'recovery-deployment-76':deployment76},holdouts,
      validation:{
        arms:{defective:preserved(defective),original:preserved(original),recovered:preserved(recovered)},
        comparisons:Object.entries(comparisons).map(([id,{saved_comparison:c}])=>({
          id,passed:c.passed_every_holdout_gate,gain:c.aggregate_primary_delta*100,
          improvedPairs:Object.values(c.regression_and_efficiency_checks.pair_deltas).flat().filter(delta=>delta>0).length,
          tokens:c.regression_and_efficiency_checks.cost_ratios.tokens,
          latency:c.regression_and_efficiency_checks.cost_ratios.seconds
        })),
        gates:recoveredCompare.saved_comparison.thresholds,
        injectedRestored:comparisons.recovered_vs_defective.confidence_discrepancies.injected_signature.restored,
        extraRestored:recoveredCompare.confidence_discrepancies.outside_signature.restored,
        tokens:recoveredCompare.saved_comparison.regression_and_efficiency_checks.cost_ratios.tokens,
        latency:recoveredCompare.saved_comparison.regression_and_efficiency_checks.cost_ratios.seconds
      }
    },
    conflictStory:{runs:{'conflict-selection-03-r2':east,'conflict-selection-04-r2':maple},
      edit:{call:callInfo(conflictCoach.call),operation:conflictCoach.operation,version_diff:conflictDiff,
        weakness:conflictResponse.weakness!,amendment:conflictResponse.append!,observations:conflictObservations},
      selection:{before:conflictMetric(sel.primary_score_pct.parent,sel.measurement_counts.parent),
        after:conflictMetric(sel.primary_score_pct.candidate,sel.measurement_counts.candidate),
        gain:sel.paired_gain_percentage_points,passed:sel.passed_frozen_gates},
      first:{before:conflictMetric(originalConflict.arms.parent.mean_primary_score_pct,originalConflict.arms.parent.metrics),
        after:conflictMetric(originalConflict.arms.candidate.mean_primary_score_pct,originalConflict.arms.candidate.metrics),
        gain:originalConflict.comparison.primary_mean_paired_gain*100,passed:originalConflict.comparison.passed,
        failures:originalConflict.comparison.reasons.length},
      followup:{before:followupMetric(followup.arms.parent),after:followupMetric(followup.arms.candidate),
        gain:followup.descriptive.aggregate_gain*100,passed:followup.official.verdict,minimum:2,
        error:followup.official.type+' · '+followup.official.message},
      retainedCycles:results.conflict_selected.cycle_decisions.filter(c=>c.cycle>2&&c.selected===conflictDiff.candidate_fingerprint).map(c=>c.cycle)
    },
    verification:{attempts:sum(u=>u.attempts),conversations:sum(u=>u.authenticated_conversations_in_index),
      spans:sum(u=>u.authenticated_spans_in_index),tokens:sum(u=>u.tokens.total_tokens),
      cost:(sum(u=>Math.round(Number(u.reported_cost_usd)*1e8))/1e8).toFixed(8),links}
  }
}
