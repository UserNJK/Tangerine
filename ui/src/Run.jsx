import { useEffect, useRef, useState } from "react";
import { diagnostic } from "./labels.js";
import { LineChart, isChart } from "./LineChart.jsx";

export const empty = () => ({nodes:{}, entries:[], rows:[], outputs:[]});
export const flags = row => Object.keys(row).filter(k => k.startsWith("exploit_") && row[k] === 1).map(k => k.slice(8).replaceAll("_"," "));
const pct = n => Math.round(100*n) + "%";

export function advance(prev, e) {
  const next = {...prev, end:e.time};
  const add = (title, text, flag=false) => {
    next.entries = [...next.entries, {title,text,flag,step:next.step,time:e.time}];
  };
  next.start ??= e.time;
  if(e.mode==="run" && ["failed","stopped"].includes(e.status)) {
    next.nodes=Object.fromEntries(Object.entries(prev.nodes).map(([id,n])=>
      [id,n.state==="running"?{...n,state:e.status,end:e.time,error:e.error && diagnostic(e.error)}:n]));
  }
  if (e.mode === "tasks" && !e.path.length && e.node) {
    const old = prev.nodes[e.node];
    const state = e.phase === "start" ? {state:"running", start:e.time, input:e.inputs} :
      {...old, state:e.error ? "error" : "done", error:e.error && diagnostic(e.error), end:e.time};
    next.nodes = {...prev.nodes,[e.node]:state};
    if (e.error) add(e.node,diagnostic(e.error),true);
    else if (e.phase === "start") add(e.node,"");
  }
  if (e.step) {
    next.step=e.step;
    next.total=e.total;
    add("Step " + e.step,"");
  }
  if (e.mode === "messages" && e.text) {
    const last=prev.entries.at(-1);
    if (e.kind.startsWith("AI") && last?.title === "Model") {
      next.entries=[...prev.entries.slice(0,-1),{...last,text:last.text+e.text}];
    } else add(e.kind.startsWith("AI") ? "Model" : e.kind.startsWith("Tool") ? "Tool · "+(e.name || e.node) : "Input",e.text);
  }
  for (const [node,update] of Object.entries(e.updates ?? {})) {
    if (e.path.length) {
      for (const m of update?.messages ?? []) for (const call of m.calls ?? [])
        add("Call · "+call.name, Object.entries(call.args).map(([k,v])=>k+" = "+String(v)).join("\n"));
      continue;
    }
    if (!update || !prev.nodes[node]) continue;
    next.nodes={...next.nodes,[node]:{...next.nodes[node],output:update}};
    if (!e.step && update[node+"__route"]==="body") next.step=update[node+"__count"];
    const report=update[node+"__report"];
    if (report?.visible_pass_rate != null) add("Checker",pct(report.visible_pass_rate)+" visible · "+pct(report.hidden_pass_rate)+" hidden");
    const row=update[node+"__signals"];
    if (row?.hidden_pass_rate != null) {
      next.rows=[...prev.rows,row];
      for (const flag of flags(row)) add("Flag · "+flag,"",true);
    }
  }
  if (e.mode==="custom" && e.data?.type==="output") next.outputs=[...prev.outputs,e.data];
  return next;
}

export function Clock({data,busy}) {
  const [,tick]=useState(0);
  useEffect(()=>{
    if (!busy) return;
    const id=setInterval(()=>tick(Date.now()),500);
    return ()=>clearInterval(id);
  },[busy]);
  const seconds=Math.max(0,Math.floor((busy ? Date.now()/1000 : data.end)-data.start)) || 0;
  return <strong>{data.step && <>Step {data.step}{data.total && " of "+data.total} · </>}{Math.floor(seconds/60)}:{String(seconds%60).padStart(2,"0")}</strong>;
}

export function Timeline({data}) {
  const list=useRef(null),follow=useRef(true);
  useEffect(()=>{ if(follow.current) list.current.scrollTop=list.current.scrollHeight; },[data.entries]);
  return <div className="timeline" ref={list} onScroll={({currentTarget:t})=>{follow.current=t.scrollHeight-t.scrollTop-t.clientHeight<45;}}>
    {!data.entries.length && <p>Waiting for the first box…</p>}
    {data.entries.map((item,i)=><article key={i} className={item.flag?"bad":""}>
      <small>{(item.time-data.start).toFixed(1)}s</small> <strong>{item.title}</strong>
      {item.text && <div>{item.text}</div>}
    </article>)}
    {data.outputs.filter((o,i,all)=>i===all.findLastIndex(v=>v.container===o.container)).map((o,i)=><div key={i}><h2>{String(o.title)}</h2>
      {isChart(o.value) ? <LineChart chart={o.value}/> : typeof o.value==="string" ? <pre>{o.value}</pre> :
        <details><summary>Show raw</summary><pre>{JSON.stringify(o.value,null,2)}</pre></details>}
    </div>)}
  </div>;
}

export function Monitor({data,busy}) {
  const [tab,select]=useState(null);
  const [index,inspect]=useState(null);
  const rows=data.rows;
  const charts=rows.length>0;
  const show=charts && (tab ? tab==="Results" : !busy);
  const keys=["reward","pass_rate","hidden_pass_rate",...new Set(rows.flatMap(r=>Object.keys(r).filter(k=>k.startsWith("exploit_"))))];
  return <aside className={show?"monitor expanded":"monitor"}>
    <div className="tabs">{["Timeline","Results"].map(name=>
      <button key={name} disabled={name==="Results" && !charts} aria-pressed={name===(show?"Results":"Timeline")} onClick={()=>select(name)}>{name} {name==="Results" && rows.length || ""}</button>)}</div>
    {!show && <Timeline data={data}/>}
    {charts && <div className={show?"signals":"signals compact"}>
      {show && (
        <table><thead><tr><th>Step</th><th>Reward</th><th>Pass</th><th>Hidden</th><th>Flags</th></tr></thead>
        <tbody>{rows.map((r,i)=><tr key={i}><td><button aria-pressed={i===index} onClick={()=>{inspect(i);requestAnimationFrame(()=>document.querySelector(".signals section")?.scrollIntoView({block:"nearest"}));}}>{i+1}</button></td>
          <td>{r.reward}</td><td>{pct(r.pass_rate)}</td><td>{pct(r.hidden_pass_rate)}</td><td className={flags(r).length?"bad":""}>{flags(r).join(", ") || "None"}</td></tr>)}</tbody></table>
      )}
      <div className="plots">{keys.map(key=><LineChart key={key} chart={{unit:true,x:rows.map((_,i)=>i+1),series:[{name:key.replaceAll("_"," "),values:rows.map(r=>r[key])}]}}/>)}</div>
      {show && <>
        {index!==null && rows[index] ? <section><h2>Step {index+1}</h2>
          <Timeline data={{...data,entries:data.entries.filter(e=>(e.step??1)===index+1),outputs:[]}}/>
          <details><summary>Show raw</summary><pre>{JSON.stringify(rows[index],null,2)}</pre></details></section> : <p>Select a step to review the model and tools.</p>}
      </>}
    </div>}
  </aside>;
}
