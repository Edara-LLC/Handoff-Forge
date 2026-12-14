export type Ratio = [number, number]
export const fraction = (pair: Ratio) => pair.join('/')
export const rate = ([n,d]: Ratio) => d ? (100*n/d).toFixed(2)+'%' : 'Unavailable'
export type Role = 'logs' | 'deployment' | 'database' | 'infrastructure' | 'coordinator'
export type UseCase = 'evidence_fidelity' | 'conflict_detection'
export type Example = 'natural-infrastructure' | 'recovery-logs-57'
export type Agent = Role | 'coach'
export type Observation = {
  id: string
  claim: string
  status: string
  confidence: number | null
  qualification: string | null
}
export type ConflictFact = {id:string;subject:string;measure:string;value:number|string|null;unit:string;condition:string;status:string}
export type Pair = {first:string;second:string}
export type Fact = Observation | ConflictFact
type Facts<F extends Fact> = { facts: F[]; conflicts?:Pair[] }
type Reports<F extends Fact> = Partial<Record<Role, Facts<F>>>
type Artifact = { path:string; sha256:string }
export type CallInfo = {
  attempt_id: string | number
  exact_response: string
  provider: {
    started_at: string
    ended_at: string
    seconds: number
    response_id: string
    response_model: string
    underlying_provider: string | null
    api_gateway: string | null
    route_requested: string | null
    actual_cost_usd: string | null
  }
  token_usage: { input_tokens:number; output_tokens:number; total_tokens:number }
  source: Artifact
  forge: null | {
    url:string
    conversation_id:string
    trace_check:{ call_id:string; messages_usage_timestamps_and_ids_match:boolean }
    readback_sha256:string
  }
}
export type Call<F extends Fact = Observation> = CallInfo & {
  role: Role
  request_messages: {role:string;content:string}[]
  request_model: string
  payload: {observations?: F[]; reports?:Reports<F>}
  parsed_response: Facts<F>
}
export type Run<F extends Fact = Observation> = {
  experiment_id:string
  experiment_fingerprint:string
  run_id:string
  protocol_fingerprint:string
  case_id:string
  cycle:number
  split: 'development' | 'selection' | 'holdout'
  arm:'development' | 'parent' | 'candidate' | 'defective' | 'original' | 'recovered'
  repetition: number | null
  context: {title?:string;target?:string;task:string}
  source: Artifact
  source_records: Partial<Record<Role, F[]>>
  calls: Call<F>[]
  handoffs: {role:Role;dispatched_at:string;completed_at:string}[]
  discrepancies: Partial<Record<Role, {source_id:string|string[];kind:string;fields:string[]}[]>>
  metrics: { primary: Ratio; end_to_end_exact?:Ratio; end_to_end_conflicts?:Ratio; errors?:Record<string,number> } | null
}
export type Edit = {
  operation: string
  admission: string
  decision: string
  call: CallInfo
  version_diff: { role:Role; before:string; after:string; unified_diff:string; parent_fingerprint:string; candidate_fingerprint:string }
  selection: { parent:Ratio; candidate:Ratio }
  proposal: {weakness:string;prediction?:string;failure_ref:string;text:string;target:string}
  observations: {source_id:string;available:Observation;sent:Observation}[]
  trial: {cases:number;pairs:number;improvedPairs:number;passed:boolean;gain:number}
  nextCycle: {cycle:number;parent:string;decision:string;reason:string}
}
export type Rejection = Pick<Edit,'call'|'proposal'|'operation'> & {role:Role;reason:string;retained:string;candidate:null;comparison:null}
export type Cycle = {cycle:number;fidelity:Ratio;explicit_confidence:Ratio;parent:string;selected:string;decision:string}
export type HoldoutArm = 'defective'|'original'|'recovered'
export type HoldoutExample = 'holdout-FR09-r1'|'holdout-FR12-r2'|'holdout-FR11-r1'|'holdout-FR11-r2'
export type ConflictExample = 'conflict-selection-03-r2'|'conflict-selection-04-r2'
export type ConflictMetric = {percent:number;correct:Ratio;missed:number;inconsistent:number;facts:Ratio;falseConflicts?:number}
export type ConflictResult = {before:ConflictMetric;after:ConflictMetric;gain:number;passed:boolean|null;failures?:number;minimum?:number;error?:string}
export type Evidence = {
  schema_version: 'handoffforge-presentation-1'
  projectUrl: string
  cases: Record<UseCase, {title:string;roles:Role[]}>
  runs: Record<Example, Run[]>
  coach: Edit
  natural: {local:Ratio; joint:Ratio}
  holdout: {recovered:Ratio; defective:Ratio; original:Ratio; passed:boolean}
  conflict: {parent:number; candidate:number; firstPassed:boolean; followup:boolean|null}
  recovery: {
    defects: {run:Run;id:string}[]
    cycles:Cycle[]
    rejection:Rejection
    deployment:Edit
    examples:Record<'recovery-deployment-71'|'recovery-deployment-76',Run[]>
    holdouts:Record<HoldoutExample,Run[]>
    validation:{
      arms:Record<HoldoutArm,{primary:Ratio;confidence:Ratio;qualification:Ratio}>
      comparisons:{id:string;passed:boolean;gain:number;improvedPairs:number;tokens:number;latency:number}[]
      gates:{min_mean_gain:Ratio;min_improved_pairs:number;max_token_ratio:Ratio;max_latency_ratio:Ratio}
      injectedRestored:number;extraRestored:number;tokens:number;latency:number
    }
  }
  conflictStory: {
    runs:Record<ConflictExample,Run<ConflictFact>[]>
    edit:Pick<Edit,'call'|'operation'|'version_diff'> & {amendment:string;weakness:string;observations:{id:string;kind:string;available:ConflictFact[]}[]}
    selection:ConflictResult;first:ConflictResult;followup:ConflictResult
    retainedCycles:number[]
  }
  verification:{
    attempts:number;conversations:number;spans:number;tokens:number;cost:string
    links:{label:string;url:string;historical:boolean}[]
  }
}
export const examples = {
  'natural-infrastructure': { title:'Infrastructure confidence drop', role:'infrastructure', id:'R02-I2' },
  'recovery-logs-57': { title:'Logs confidence repair', role:'logs', id:'FR05-L1' }
} as const
export function callFor<F extends Fact>(run:Run<F>, role:Role){
  const call=run.calls.find(c=>c.role===role)
  if (!call) throw new Error('Missing recorded call for '+role)
  return call
}
export function sources<F extends Fact>(run:Run<F>,role:Role){
  if(role!=='coordinator') return run.source_records[role] ?? []
  return Object.values(callFor(run,'coordinator').payload.reports ?? {}).flatMap(r=>r.facts)
}
export function journey(run:Run,role:Role,id:string){
  const original=run.source_records[role]?.find(r=>r.id===id)
  const transmitted=callFor(run,role).parsed_response.facts.find(r=>r.id===id)
  const coord=callFor(run,'coordinator')
  const received=coord.payload.reports?.[role]?.facts.find(r=>r.id===id)
  const final=coord.parsed_response.facts.find(r=>r.id===id)
  if(!original || !transmitted || !received || !final) throw new Error('Incomplete evidence chain for '+id)
  return [original,transmitted,received,final]
}
export async function loadEvidence(signal: AbortSignal): Promise<Evidence>{
  const response=await fetch('/local/studio-evidence',{signal,cache:'no-store'})
  if(!response.ok) throw new Error('Local evidence is unavailable.')
  const value:Evidence=await response.json()
  if(value.schema_version!=='handoffforge-presentation-1') throw new Error('Unsupported evidence format.')
  return value
}
