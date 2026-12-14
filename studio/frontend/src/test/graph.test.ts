import { describe,it,expect,beforeEach } from 'vitest';
import { NodeChangeset } from '@xyflow/react';
import complete from './completed.json';
import failed from './failed.json';
import type { Run } from '../types';
import { connections,defaultPositions,agentState,edgeState,loadPositions,makeEdges,reached,safeNodeChanges,type AgentNode } from '../utils/graph';
const r=complete as unknown as Run,f=failed as unknown as Run;
describe('actual fixed graph and event projection',()=>{
 beforeEach(()=>localStorage.clear());
 it('has exactly four agents, with input/output elements and three converging branches',()=>{expect(Object.keys(defaultPositions)).toHaveLength(6);expect(connections.filter(c=>c[2]==='coordinator').map(c=>c[1])).toEqual(['logs','deployment','database']);expect(connections.map(c=>`${c[1]}→${c[2]}`)).not.toContain('logs→deployment');});
 it('accepts only presentation changes and blocks deletion/addition/replacement',()=>{const node:AgentNode={id:'logs',type:'agent',position:{x:1,y:2},data:{id:'logs',status:'Waiting',detail:'',active:false}};const changes=safeNodeChanges([{type:'remove',id:'logs'},{type:'position',id:'logs',position:{x:123,y:77}}]);const next=new NodeChangeset<AgentNode>(changes).applyTo([node]);expect(next).toHaveLength(1);expect(next[0].position.x).toBe(123);expect(next[0].data.id).toBe('logs');});
 it('forbids reconnection and deletion on every edge',()=>{for(const e of makeEdges(r,16,null)){expect(e.reconnectable).toBe(false);expect(e.deletable).toBe(false);}});
 it('does not show future activity or a final answer before delivery',()=>{expect(agentState(r,'logs',-1).status).toBe('Waiting');expect(agentState(r,'logs',2).status).toBe('Running');expect(agentState(r,'logs',3).status).toBe('Completed');expect(agentState(r,'final-output',14).status).toBe('Waiting');expect(agentState(r,'final-output',15).status).toBe('Completed');expect(edgeState(r,'logs-coordinator',3)).toBe('waiting');expect(edgeState(r,'logs-coordinator',4)).toBe('delivered');});
 it('keeps the failed run stopped at its real rejected stage',()=>{const end=f.events.length-1;expect(agentState(f,'deployment',end).status).toBe('Rejected output');expect(agentState(f,'coordinator',end).status).toBe('Not reached');expect(agentState(f,'final-output',end).status).toBe('Not reached');expect(edgeState(f,'deployment-coordinator',end)).toBe('rejected');expect(f.final).toBeNull();});
 it('persists only visual positions and handles malformed storage',()=>{localStorage.setItem('hff-layout-v1',JSON.stringify({logs:{x:900,y:400}}));expect(loadPositions().logs.x).toBe(900);expect(loadPositions().coordinator).toEqual(defaultPositions.coordinator);localStorage.setItem('hff-layout-v1','bad');expect(loadPositions()).toEqual(defaultPositions);expect(reached(null,50)).toBe(false);});
});
