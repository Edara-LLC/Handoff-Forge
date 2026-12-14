import { useMemo } from 'react'
import { Transport } from '../components/Timeline'
import { useReplay } from '../hooks/useReplay'
import { CommunicationGraph, deliveries, identity } from './CommunicationGraph'
import { type Agent, type Fact, type Role, type Run } from './evidence'

const idle=()=>{}
export const speeds=[.5,1,1.5,2]
export const handoffInterval=1450
type Playback=ReturnType<typeof useReplay>

export function PlaybackControls({replay,count,label,caption,timestamp}:{replay:Playback;count:number;label:string;caption?:string;timestamp?:string}){
  return <div className="story-transport">
    <Transport replay={replay} count={count} label={label}/>
    <select className="story-speed" aria-label="Playback speed" value={replay.speed} onChange={e=>replay.setSpeed(Number(e.target.value))}>
      {speeds.map(speed=><option value={speed} key={speed}>{speed}×</option>)}
    </select>
    {caption && <p aria-live="polite">{caption}</p>}
    {timestamp && <time dateTime={timestamp} title={'Original UTC · '+timestamp}>{timestamp.slice(11,19)} UTC</time>}
  </div>
}

export function Runtime({
  run,roles,inspect,selected,preserved,startComplete=false,id:focusId=''
}:{
  run:Run<Fact>;roles:Role[];inspect:(role:Role)=>void;selected?:Agent
  preserved?:Role[];startComplete?:boolean;id?:string
}){
  const sequence=useMemo(()=>{
    const order=deliveries(run)
    const coordinator=run.handoffs.find(h=>h.role==='coordinator')!
    return [
      ...order.map(h=>({label:identity[h.role][0]+' sent its report',time:h.completed_at})),
      {label:'Coordinator received the three reports',time:coordinator.dispatched_at},
      {label:'Coordinator returned the final report',time:coordinator.completed_at}
    ]
  },[run])
  const source=useMemo(()=>({id:run.experiment_id+'/'+run.case_id+'/'+run.arm,events:sequence,interval:handoffInterval,
    initial:startComplete?sequence.length-1:-1}),[run,sequence,startComplete])
  const replay=useReplay(source,idle)
  const current=sequence[replay.cursor]
  return <section aria-label="Historical execution replay" className="runtime-replay">
    <CommunicationGraph roles={roles} run={run} selected={selected??'coach'} select={role=>{replay.pause();inspect(role)}} step={replay.cursor+1}
      playing={replay.playing} duration={handoffInterval/replay.speed} preserved={preserved}/>
    <div className="runtime-steps" aria-label="Recorded handoffs">
      {sequence.map((event,index)=><button key={event.label} title={event.time} aria-current={replay.cursor===index?'step':undefined}
        onClick={()=>replay.seek(index)}>{event.label.replace(' sent its report','').replace('Coordinator received the three reports','Received').replace('Coordinator returned the final report','Final report')}</button>)}
    </div>
    <PlaybackControls replay={replay} count={sequence.length} label={replay.cursor===sequence.length-1?'Replay handoffs':'Play handoffs'}
      caption={current?.label??(focusId?'Follow '+focusId+' through the team.':'Reports play in their recorded delivery order.')} timestamp={current?.time}/>
  </section>
}
