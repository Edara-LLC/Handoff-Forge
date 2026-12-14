import { useEffect,useState } from 'react';
type ReplaySource = {id:string;events:readonly unknown[];interval?:number;initial?:number}
export function useReplay(run:ReplaySource|null,onEvent:(index:number)=>void){
 const [cursor,setCursor]=useState(run?.initial??-1),[playing,setPlaying]=useState(false),[speed,setSpeed]=useState(1);
 useEffect(()=>{setCursor(run?.initial??-1);setPlaying(false);},[run?.id]);
 useEffect(()=>{if(!playing||!run)return;if(cursor>=run.events.length-1){setPlaying(false);return;}const timer=window.setTimeout(()=>{setCursor(n=>n+1);onEvent(cursor+1);},(run.interval??1000)/speed);return()=>window.clearTimeout(timer);},[playing,cursor,run,speed,onEvent]);
 const seek=(n:number)=>{setPlaying(false);const next=Math.max(-1,Math.min(n,(run?.events.length??0)-1));setCursor(next);onEvent(next);};
 const play=()=>{if(!run)return;if(cursor>=run.events.length-1)setCursor(-1);setPlaying(true);};
 return {cursor,playing,speed,setSpeed,play,pause:()=>setPlaying(false),seek,restart:()=>seek(-1),next:()=>seek(cursor+1),previous:()=>seek(cursor-1)};
}

