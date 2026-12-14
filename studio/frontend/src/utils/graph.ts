import type { Edge, Node, NodeChange, XYPosition } from '@xyflow/react';
import type { Run, Role } from '../types';
export const identities={
 'incident-input':{name:'Incident input',description:'One task. Three evidence scopes.',color:'#8c99ad',type:'INPUT'},
 logs:{name:'Logs Agent',description:'Application logs & symptoms',color:'#68a7ff',type:'SPECIALIST'},
 deployment:{name:'Deployment Agent',description:'Releases & configuration',color:'#e9b76c',type:'SPECIALIST'},
 database:{name:'Database Agent',description:'Metrics, units & baselines',color:'#52ccbc',type:'SPECIALIST'},
 coordinator:{name:'Coordinator',description:'Synthesis from received reports',color:'#b397ff',type:'SYNTHESIS'},
 'final-output':{name:'Final result',description:'Diagnosis & stated uncertainty',color:'#9eafa9',type:'OUTPUT'}
} as const;
export type NodeId=keyof typeof identities;
export const defaultPositions:Record<NodeId,XYPosition>={'incident-input':{x:40,y:280},logs:{x:350,y:50},deployment:{x:350,y:280},database:{x:350,y:510},coordinator:{x:690,y:280},'final-output':{x:1030,y:280}};
export const connections=[['incident-logs','incident-input','logs'],['incident-deployment','incident-input','deployment'],['incident-database','incident-input','database'],['logs-coordinator','logs','coordinator'],['deployment-coordinator','deployment','coordinator'],['database-coordinator','database','coordinator'],['coordinator-final','coordinator','final-output']] as const;
export type AgentNode=Node<{id:NodeId;status:string;detail:string;active:boolean},'agent'>;
export function reached(index:number|null,cursor:number){return index!==null&&index<=cursor;}
export function agentState(run:Run|null,id:NodeId,cursor:number){
 if(!run)return {status:'Not started',detail:'Select a recorded investigation'};
 if(id==='incident-input')return {status:cursor>=0?'Available':'Waiting',detail:run.case_id};
 if(id==='final-output')return reached(run.final_index,cursor)?{status:'Completed',detail:run.final?.root_cause.replaceAll('_',' ')??'Result recorded'}:{status:run.status==='failed'&&cursor===run.events.length-1?'Not reached':'Waiting',detail:'Available after diagnosis delivery'};
 const a=run.agents[id];
 if(reached(a.response_index,cursor))return {status:a.validation==='rejected'?'Rejected output':a.failure?'Failed':a.validation==='accepted'?'Completed':'Response recorded',detail:a.failure??(a.tokens===null?'Usage unavailable':`${a.tokens.toLocaleString()} tokens recorded`)};
 if(reached(a.request_index,cursor))return {status:'Running',detail:'Replaying a recorded request'};
 if(reached(a.input_index,cursor))return {status:'Assigned',detail:'Authorized evidence assigned'};
 return {status:cursor===run.events.length-1&&run.status==='failed'?'Not reached':'Waiting',detail:id==='coordinator'?'Receives delivered specialist reports':'Awaiting its recorded assignment'};
}
export function edgeState(run:Run|null,id:string,cursor:number){
 if(!run)return 'waiting';
 if(id.startsWith('incident-')){const role=id.replace('incident-','') as Role;return reached(run.agents[role].input_index,cursor)?'delivered':'waiting';}
 if(id==='coordinator-final')return reached(run.final_index,cursor)?'delivered':'waiting';
 const role=id.replace('-coordinator','') as Role,a=run.agents[role];
 if(reached(a.response_index,cursor)&&a.validation==='rejected')return 'rejected';
 if(reached(a.handoff_index,cursor)&&a.validation!=='rejected')return 'delivered';
 if(reached(a.response_index,cursor)&&a.failure)return 'failed';
 return 'waiting';
}
export function loadPositions():Record<NodeId,XYPosition>{
 try{const saved=JSON.parse(localStorage.getItem('hff-layout-v1')??'null') as Record<string,XYPosition>|null;return Object.fromEntries(Object.entries(defaultPositions).map(([id,pos])=>[id,saved?.[id]&&Number.isFinite(saved[id].x)&&Number.isFinite(saved[id].y)?saved[id]:pos])) as Record<NodeId,XYPosition>;}catch{return defaultPositions;}
}
export function safeNodeChanges(changes:NodeChange<AgentNode>[]){return changes.filter(c=>c.type==='position'||c.type==='select'||c.type==='dimensions');}
export function makeEdges(run:Run|null,cursor:number,activeEdge:string|null):Edge[]{return connections.map(([id,source,target])=>{const state=edgeState(run,id,cursor);return {id,source,target,type:'default',reconnectable:false,deletable:false,selectable:true,animated:id===activeEdge,className:`flow-edge ${state}`,data:{state},style:{stroke:state==='rejected'||state==='failed'?'#ed7783':state==='delivered'?'#708cbe':'#343c4c',strokeWidth:id===activeEdge?3:1.7},markerEnd:{type:'arrowclosed' as never,color:state==='delivered'?'#708cbe':'#445066'}};});}
