import { Handle,Position,type NodeProps } from '@xyflow/react';
import { ArrowDownToLine,ChartNoAxesCombined,FileInput,Layers,Logs,Network } from 'lucide-react';
import { identities,type AgentNode } from '../utils/graph';
import type { CSSProperties } from 'react';
const icons={'incident-input':FileInput,logs:Logs,deployment:Layers,database:ChartNoAxesCombined,coordinator:Network,'final-output':ArrowDownToLine};
export function AgentCard({data,selected}:NodeProps<AgentNode>){const info=identities[data.id],Icon=icons[data.id];return <div className={`agent-card ${selected?'is-selected':''} ${data.active?'is-active':''} ${data.status==='Rejected output'||data.status==='Failed'?'is-error':''}`} style={{'--agent-color':info.color} as CSSProperties} data-testid={`agent-${data.id}`}>
 {data.id!=='incident-input'&&<Handle type="target" position={Position.Left} isConnectable={false}/>}
 <div className="agent-eyebrow"><span>{info.type}</span><span className="node-number">{data.id==='coordinator'?'04':data.id==='logs'?'01':data.id==='deployment'?'02':data.id==='database'?'03':'◇'}</span></div>
 <div className="agent-heading"><div className="agent-icon"><Icon size={19}/></div><strong>{info.name}</strong></div>
 <p>{info.description}</p><div className="agent-status"><span className={`status-dot ${data.status.replaceAll(' ','-').toLowerCase()}`}/><span>{data.status}</span></div><div className="node-detail" title={data.detail}>{data.detail}</div>
 {data.id!=='final-output'&&<Handle type="source" position={Position.Right} isConnectable={false}/>}
 </div>}
