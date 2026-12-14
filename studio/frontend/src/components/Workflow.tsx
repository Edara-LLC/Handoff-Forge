import { useCallback,useEffect,useRef,useState } from 'react';
import { ReactFlow,Background,Controls,NodeChangeset,useReactFlow,useNodesInitialized,ReactFlowProvider,BackgroundVariant } from '@xyflow/react';
import { Maximize2,RotateCcw } from 'lucide-react';
import type { Run,Selection } from '../types';
import { AgentCard } from './AgentCard';
import { agentState,defaultPositions,identities,loadPositions,makeEdges,safeNodeChanges,type AgentNode,type NodeId } from '../utils/graph';
const nodeTypes={agent:AgentCard};
const fitOptions={padding:{top:'12%',bottom:'18%',x:'7%'}} as const;
function Graph({run,cursor,selection,onSelect}:{run:Run|null;cursor:number;selection:Selection;onSelect:(s:Selection)=>void}){
 const [positions,setPositions]=useState(loadPositions);const [nodes,setNodes]=useState<AgentNode[]>([]);const flow=useReactFlow();
 const flowRef=useRef(flow);flowRef.current=flow;
 const initialized=useNodesInitialized();
 const event=run?.events[cursor];
 useEffect(()=>{setNodes(previous=>Object.keys(identities).map(key=>{const id=key as NodeId;return {...previous.find(node=>node.id===id),id,type:'agent',position:positions[id],initialWidth:236,initialHeight:160,selected:selection?.kind==='node'&&selection.id===id,deletable:false,connectable:false,data:{id,...agentState(run,id,cursor),active:event?.node_id===id}};}));},[run,cursor,selection,positions,event?.node_id]);
 useEffect(()=>{if(!initialized)return;let frame=0;const fit=()=>{cancelAnimationFrame(frame);frame=requestAnimationFrame(()=>void flowRef.current.fitView(fitOptions));};fit();window.addEventListener('resize',fit);return()=>{window.removeEventListener('resize',fit);cancelAnimationFrame(frame);};},[initialized]);
 const change=useCallback((changes:NodeChangeset<AgentNode>)=>{setNodes(n=>new NodeChangeset<AgentNode>(safeNodeChanges(changes.toArray())).applyTo(n));},[]);
 const reset=()=>{setPositions(defaultPositions);localStorage.removeItem('hff-layout-v1');window.setTimeout(()=>void flow.fitView({...fitOptions,duration:250}),30);};
 return <div className="graph-surface" aria-label="Fixed four-agent workflow"><ReactFlow<AgentNode> nodes={nodes} edges={makeEdges(run,cursor,event?.edge_id??null).map(e=>({...e,selected:selection?.kind==='edge'&&selection.id===e.id}))} nodeTypes={nodeTypes} onNodesChange={change} onNodeDragStop={(_,node)=>{const next={...positions,[node.id]:node.position};setPositions(next);localStorage.setItem('hff-layout-v1',JSON.stringify(next));}} onNodeClick={(_,node)=>onSelect({kind:'node',id:node.id})} onEdgeClick={(_,edge)=>onSelect({kind:'edge',id:edge.id})} onPaneClick={()=>onSelect(null)} nodeDragThreshold={0} nodesConnectable={false} edgesReconnectable={false} deleteKeyCode={null} onEdgesChange={()=>{}} fitView fitViewOptions={fitOptions} minZoom={.25} maxZoom={1.5} className="dark" proOptions={{hideAttribution:false}}>
 <Background color="#283041" gap={22} size={1} variant={BackgroundVariant.Dots}/><Controls showInteractive={false}/>
 </ReactFlow><div className="canvas-caption"><span className="tiny-label">FIXED EXECUTION TOPOLOGY</span><span>Three evidence scopes. One shared diagnosis.</span></div><div className="canvas-tools"><button onClick={reset} title="Reset visual layout"><RotateCcw size={14}/> Reset layout</button><button onClick={()=>void flow.fitView({...fitOptions,duration:250})} title="Fit workflow"><Maximize2 size={14}/></button></div><div className="canvas-legend"><span><i className="legend-delivered"/>Recorded delivery</span><span><i className="legend-waiting"/>Not reached</span><span>Drag to arrange · scroll to zoom</span></div></div>;
}
export function Workflow(props:Parameters<typeof Graph>[0]){return <ReactFlowProvider><Graph {...props}/></ReactFlowProvider>}

