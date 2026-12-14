import { lazy, Suspense, useEffect, useState } from 'react'
import { ArrowUpRight, ChartNoAxesColumn, History, LayoutGrid, LoaderCircle, Workflow } from 'lucide-react'
import { loadEvidence, type Evidence, type UseCase } from './evidence'
import { Mark, Overview } from './Overview'
import './studio.css'
import './story.css'
import './final.css'
import './simplified.css'
const Studio=lazy(()=>import('./Studio').then(module=>({default:module.Studio})))
const Results=lazy(()=>import('./Results').then(module=>({default:module.Results})))

const pages=[
  ['overview','Overview',LayoutGrid],
  ['studio','Agent Studio',Workflow],
  ['results','Results & Verification',ChartNoAxesColumn]
] as const
export function Shell({data}:{data:Evidence}){
  const [path,setPath]=useState(location.hash)
  useEffect(()=>{
    const change=()=>{setPath(location.hash); window.scrollTo(0,0)}
    window.addEventListener('hashchange',change)
    return ()=>window.removeEventListener('hashchange',change)
  },[])
  const [,name,choice,scene]=path.split('/')
  const page=pages.find(([key])=>key===name)?.[0] ?? 'overview'
  const active:UseCase=choice==='conflict_detection'?choice:'evidence_fidelity'
  const open=(id:UseCase,anchor?:'problem'|'validation')=>{location.hash='/studio/'+id+(anchor?'/'+anchor:'')}
  return <>
    <header className="mast"><div className="header-inner">
      <a href="#/overview" className="brand"><Mark/>HandoffForge</a>
      <nav aria-label="Primary">{pages.map(([key,title,Icon])=><a key={key} href={'#/'+key} aria-current={page===key?'page':undefined}><Icon size={16}/>{title}</a>)}</nav>
      <div className="header-end"><span><History size={15}/> Historical replay</span><a href={data.projectUrl} target="_blank" rel="noreferrer">Agent Lens <ArrowUpRight size={15}/></a></div>
    </div></header>
    {page==='overview'?<Overview data={data} open={open}/>:<Suspense fallback={<div className="loading" role="status">Opening the archive…</div>}>
      {page==='studio'?<Studio key={active+'/'+scene} data={data} active={active} open={open}
        initialStage={scene==='validation'?4:scene==='problem'?2:0}/>:<Results data={data}/>}
    </Suspense>}
  </>
}

export default function App(){
  const [data,setData]=useState<Evidence>()
  const [failed,setFailed]=useState(false)
  useEffect(()=>{
    const abort=new AbortController()
    loadEvidence(abort.signal).then(setData).catch(()=>{if(!abort.signal.aborted)setFailed(true)})
    return ()=>abort.abort()
  },[])
  if(failed) return <main className="results" role="alert"><Mark/><h1>Local evidence unavailable</h1><p>Start the local Studio with npm run dev or npm run preview from studio/frontend. The recorded archive must match the reviewed handoff.</p><button className="primary" onClick={()=>location.reload()}>Reload evidence</button></main>
  return data?<Shell data={data}/>:<div className="loading" role="status"><LoaderCircle/> Reading recorded evidence…</div>
}
