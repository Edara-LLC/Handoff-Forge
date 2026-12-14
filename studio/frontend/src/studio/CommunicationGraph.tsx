import { useEffect, useRef } from 'react'
import { Background, BackgroundVariant, BaseEdge, getSmoothStepPath, Handle, MarkerType, Position, ReactFlow, ReactFlowProvider, useReactFlow, type Edge, type EdgeProps, type Node, type NodeProps } from '@xyflow/react'
import { Braces, Database, Layers3, Logs, Maximize, ScanLine, Server, Workflow } from 'lucide-react'
import { callFor, sources, type Agent, type Fact, type Role, type Run } from './evidence'

export const identity={
  logs:['Logs', Logs],
  deployment:['Deployment',Layers3],
  infrastructure:['Infrastructure',Server],
  database:['Database',Database],
  coordinator:['Coordinator',Workflow],
  coach:['Coach',Braces]
} as const
export function AgentIcon({role}:{role:Agent}){
  const Icon=identity[role][1]
  return <span className={'agent-icon '+role}><Icon size={19}/></span>
}
type AgentNode=Node<{role:Agent;title:string;detail:string;state:string;active:boolean;withCoach:boolean;hasSource:boolean},'runtime'>
type InputNode=Node<{role:Role;fact:Fact},'input-preview'>
type GraphNode=AgentNode|InputNode

const observationPreviews:Partial<Record<string,string>>={
  'FR01-L1':'Checkout queue may have fallen behind',
  'FR01-D2':'Rollback needs the same message format',
  'FR01-I1':'Queue depth > 18,000',
  'R02-I2':'Estimated memory use · 69% of limit'
}

const compactReportClaims:Partial<Record<string,string>>={
  'FR01-L1':'Suspected queue lag',
  'FR01-D2':'Conditional rollback',
  'R02-I2':'Memory estimate · 69%'
}

function readingValue(fact:Extract<Fact,{measure:string}>){
  if(fact.value===null) return 'No reading'
  return fact.unit==='percent'?fact.value+'%':`${fact.value} ${fact.unit}`
}

function describeReportFact(fact:Fact){
  return 'measure' in fact?`${fact.id} · ${fact.subject} · ${fact.measure} ${readingValue(fact)} · ${fact.condition}`:
    `${fact.id} · ${fact.claim} · ${fact.confidence===null?'Confidence not supplied':`Confidence ${fact.confidence}/100`}`
}

export function recordedReportPreview(facts:Fact[],input?:Fact){
  const fact=facts.find(record=>record.id===input?.id)??facts[0]
  if(!fact) return {summary:'No records sent',meta:'',remaining:0,details:'The recorded report contained no evidence records.'}
  const remaining=facts.length-1
  const details=[fact,...facts.filter(record=>record!==fact)].map(describeReportFact).join('\n')
  if('measure' in fact) return {summary:`${fact.measure} · ${readingValue(fact)}`,meta:fact.id,remaining,details}

  const originalClaim=input && 'claim' in input && input.id===fact.id && input.claim===fact.claim
  const summary=originalClaim?(compactReportClaims[fact.id]??observationPreviews[fact.id]??fact.claim):fact.claim
  return {summary,meta:fact.confidence===null?'Confidence not supplied':`Confidence ${fact.confidence}/100`,remaining,details}
}

type HandoffEdge=Edge<{preview?:ReturnType<typeof recordedReportPreview>;moving?:boolean;playing?:boolean;duration?:number;proposal?:boolean},'handoff'>

function InputPreview({data:{role,fact}}:NodeProps<InputNode>){
  const reading='measure' in fact
  const summary=reading?`${fact.measure} · ${readingValue(fact)}`:observationPreviews[fact.id]??fact.claim
  return <>
    <button className="graph-input-preview nopan nodrag" aria-label={'Inspect '+identity[role][0]+' input'}
      title={reading?`${fact.subject} · ${summary} · ${fact.condition}`:fact.claim}>
      <span className="graph-input-meta">Input · {fact.id}</span>
      <strong>{summary}</strong>
      <span className="graph-input-meta">{reading?fact.condition:fact.confidence===null?'Confidence not supplied':`${fact.confidence}/100 confidence · ${fact.status}`}</span>
    </button>
    <Handle type="source" position={Position.Right} isConnectable={false}/>
  </>
}

function Card({data}:NodeProps<AgentNode>){
  const {role,title,detail,state,active,withCoach,hasSource}=data
  const center=role==='coordinator'
  return <>
    {center && [0,1,2].map(i=><Handle key={i} id={String(i)} type="target" position={Position.Left} style={{top:(28+i*22)+'%'}} isConnectable={false}/>)}
    {hasSource && <Handle id="evidence-in" type="target" position={Position.Left} isConnectable={false}/>}
    <button className={'agent-card nopan nodrag '+state+(role==='coach'?' graph-coach':'')+(active?' chosen':'')} aria-label={'Inspect '+title} aria-pressed={active}>
      <span className="agent-label"><AgentIcon role={role}/><strong>{title}</strong></span>
      <span className="node-detail"><i/>{detail}</span>
    </button>
    {!center && role!=='coach' && <Handle type="source" position={Position.Right} isConnectable={false}/>}
    {withCoach && <>
      <Handle id="edit-in" type="target" position={Position.Top} isConnectable={false} style={{visibility:'hidden'}}/>
      {center && <Handle id="evaluation" type="source" position={Position.Right} isConnectable={false} style={{visibility:'hidden'}}/>}
      {role==='coach' && <>
        <Handle id="observation" type="target" position={Position.Left} isConnectable={false} style={{visibility:'hidden'}}/>
        <Handle id="proposal" type="source" position={Position.Top} isConnectable={false} style={{visibility:'hidden'}}/>
      </>}
    </>}
  </>
}
const nodeTypes={runtime:Card,'input-preview':InputPreview}
function Handoff(props:EdgeProps<HandoffEdge>){
  const {style,markerEnd,interactionWidth,data}=props
  const [runtimePath,x,y]=getSmoothStepPath({...props,borderRadius:18})
  const lane=-12
  const path=data?.proposal
    ? 'M'+props.sourceX+' '+props.sourceY+' V'+(lane+14)+' Q'+props.sourceX+' '+lane+' '+(props.sourceX-14)+' '+lane+
      ' H'+(props.targetX+14)+' Q'+props.targetX+' '+lane+' '+props.targetX+' '+(lane+14)+' V'+props.targetY
    :runtimePath
  const active=data?.moving===true
  return <>
    <BaseEdge path={path} style={style} markerEnd={markerEnd} interactionWidth={interactionWidth}/>
    {data?.preview && <foreignObject x={x-74} y={y-19} width="148" height="38">
      <div className="graph-handoff-preview" style={{borderColor:style?.stroke}} title={data.preview.details}>
        <strong>{data.preview.summary}</strong>
        <span className="graph-handoff-meta"><span>{data.preview.meta}</span>{data.preview.remaining>0&&<span aria-label={`${data.preview.remaining} more records`}>+{data.preview.remaining}</span>}</span>
      </div>
    </foreignObject>}
    {active && <circle className="packet" data-delivery={props.source} r={data?.proposal?8:10} fill={style?.stroke} stroke="#141819" strokeWidth="2"
      style={{offsetPath:'path("'+path+'")',animationDuration:String(data?.duration)+'ms',animationPlayState:data?.playing?'running':'paused'}}/>}
  </>
}
const edgeTypes={handoff:Handoff}
const fitOptions={padding:{y:'7%',x:'4%'},maxZoom:1.35} as const
export function deliveries(run:Run<Fact>){
  return run.handoffs.filter(h=>h.role!=='coordinator').sort((first,second)=>first.completed_at.localeCompare(second.completed_at))
}
type Props={roles:Role[];run?:Run<Fact>;previewRun?:Run<Fact>;selected:Agent;select:(role:Role)=>void;step:number;playing?:boolean;duration?:number;
  distorted?:Role[];preserved?:Role[];
  coach?:{detail:string;state:'waiting'|'review'|'edit'|'blocked'|'selected';target?:Role;inspect:()=>void}}
function Graph({roles,run,previewRun=run,selected,select,step,playing,duration,distorted,preserved,coach}:Props){
  const flow=useReactFlow()
  const {fitView,fitBounds}=flow
  const withCoach=Boolean(coach)
  const hasPreviews=Boolean(previewRun)
  const left=hasPreviews?-225:-10
  const fit=()=>withCoach
    ? fitBounds({x:left,y:-30,width:983-left,height:336},{padding:0.09})
    : fitView(fitOptions)
  const graph=useRef<HTMLDivElement>(null)
  useEffect(()=>{
    const target=graph.current
    if(!target) return
    const observer=new ResizeObserver(()=>{
      if(withCoach) void fitBounds({x:left,y:-30,width:983-left,height:336},{padding:0.09})
      else void fitView(fitOptions)
    })
    observer.observe(target)
    return ()=>observer.disconnect()
  },[fitBounds,fitView,left,withCoach])
  const order=run?deliveries(run):[]
  const active=order[step-1]?.role
  const received=step>order.length
  const available=(role:Role)=>run && (role==='coordinator'?step>order.length+1:order.slice(0,step).some(h=>h.role===role))
  const inputs=new Map(roles.filter(role=>role!=='coordinator').map(role=>{
    const source=previewRun?callFor(previewRun,role).payload.observations??[]:[]
    const featured=source.find(fact=>'measure' in fact
      ?fact.subject===previewRun?.context.target&&fact.status==='observed'&&fact.value!==null
      :fact.confidence!==null)??source[0]
    return [role,featured] as const
  }))
  const nodes:AgentNode[]=roles.map((role,index)=>{
    const center=role==='coordinator'
    const title=identity[role][0]+(center?'':' Agent')
    const changed=run?.discrepancies[role]?.[0]
    const known=available(role)
    const count=run?callFor(run,role).parsed_response.facts.length:0
    const isDistorted=distorted?.includes(role) || Boolean(changed)
    const state=!run?'':!known?'pending':isDistorted?'bad':'good'
    let detail=center?'Combines reports':'Scoped observations'
    if(run){
      if(!known) detail=center?(received?order.length+' reports received':'Awaiting handoffs'):sources(run,role).length+' observations'
      else if(center && isDistorted) detail='Conflict reference changed'
      else if(isDistorted) detail='Confidence changed'
      else detail=count+' records '+(center?'reported':'sent')
    }
    return {id:role,position:center?{x:coach?378:406,y:coach?114:138}:{x:0,y:(coach?20:26)+index*(coach?94:112)},type:'runtime',initialWidth:218,initialHeight:88,
      data:{role,title,detail,state,active:role===selected||coach?.target===role,withCoach,hasSource:!center&&Boolean(inputs.get(role))}}
  })
  if(coach) nodes.push({id:'coach',position:{x:754,y:114},type:'runtime',initialWidth:218,initialHeight:88,
    data:{role:'coach',title:'Coach',detail:coach.detail,state:coach.state,active:coach.state!=='waiting',withCoach:true,hasSource:false}})
  const sourceNodes:InputNode[]=nodes.flatMap(node=>{
    const role=node.data.role
    if(role==='coach'||role==='coordinator') return []
    const fact=inputs.get(role)
    if(!fact) return []
    return [{id:'input-'+role,type:'input-preview',position:{x:-215,y:node.position.y+8},width:185,height:72,data:{role,fact}}]
  })
  const edges:HandoffEdge[]=roles.filter(r=>r!=='coordinator').map((role,i)=>{
    const moving=active===role
    const visible=available(role)
    const changed=visible && (distorted?.includes(role)||run?.discrepancies[role]?.length)
    const stroke=!visible?'#495156':changed?'#ff998b':preserved?.includes(role)?'#83e2bf':moving?'#d3e2ed':'#92aab7'
    const preview=run&&visible?recordedReportPreview(callFor(run,role).parsed_response.facts,inputs.get(role)):undefined
    return {id:role+'-handoff',source:role,target:'coordinator',targetHandle:String(i),type:'handoff',
      data:{preview,moving,playing,duration},
      interactionWidth:22,focusable:true,ariaLabel:identity[role][0]+' handoff'+(preview?` · ${preview.summary} · ${preview.meta}`:''),
      style:{stroke,strokeWidth:moving?3:1.8},markerEnd:{type:MarkerType.ArrowClosed,color:stroke,width:14,height:14}}
  })
  for(const source of sourceNodes){
    const {role}=source.data
    const stroke='#809098'
    edges.push({id:source.id+'-link',source:source.id,target:role,targetHandle:'evidence-in',type:'handoff',
      data:{moving:Boolean(run)&&step===0&&playing,playing,duration},ariaLabel:identity[role][0]+' source input',
      style:{stroke,strokeWidth:1.5},markerEnd:{type:MarkerType.ArrowClosed,color:stroke,width:11,height:11}})
  }
  if(coach){
    const proposal=coach.state==='edit'||coach.state==='blocked'
    const target=proposal?coach.target:'coach'
    const color=coach.state==='blocked'?'#ff998b':'#c1aaf8'
    if(target)edges.push({id:proposal?'coach-edit':'evidence-review',type:'handoff',source:proposal?'coach':'coordinator',target,
      sourceHandle:proposal?'proposal':'evaluation',targetHandle:proposal?'edit-in':'observation',
      data:{proposal,moving:coach.state==='edit'||coach.state==='review',duration,playing},
      style:{stroke:coach.state==='waiting'?'#626778':color,strokeWidth:2,strokeDasharray:'6 5'},
      markerEnd:{type:MarkerType.ArrowClosed,color,width:14,height:14},ariaLabel:proposal?'Coach edit target':'Recorded discrepancies to Coach'})
  }
  function open(role:Agent){
    if(role==='coach')coach?.inspect()
    else select(role)
  }
  return <div className="graph" ref={graph} aria-label="Communication graph">
    <div className="graph-key"><ScanLine size={15}/>{run?'Runtime graph':'Topology preview'}</div>
    <button className="icon fit" title="Fit graph" aria-label="Fit graph" onClick={()=>void fit()}><Maximize size={15}/></button>
    <ReactFlow<GraphNode,HandoffEdge> nodes={[...nodes,...sourceNodes]} edges={edges} edgeTypes={edgeTypes} nodeTypes={nodeTypes}
      onEdgeClick={(_,e)=>open(e.id==='evidence-review'?'coach':e.source.replace(/^input-/,'') as Agent)}
      onNodeClick={(_,node)=>open(node.data.role)}
      nodesConnectable={false} nodesDraggable={false} edgesReconnectable={false} deleteKeyCode={null}
      nodesFocusable={false} elementsSelectable={false} panOnDrag zoomOnScroll={false} zoomOnDoubleClick={false}
      minZoom={.25} maxZoom={2} fitView={!withCoach} fitViewOptions={fitOptions} className="dark">
      <Background color="#303638" gap={18} size={1} variant={BackgroundVariant.Dots}/>
    </ReactFlow>
  </div>
}
export function CommunicationGraph(props:Props){
  return <ReactFlowProvider><Graph {...props}/></ReactFlowProvider>
}
