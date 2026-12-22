import { useEffect, useState } from "react";
import { Fruit, FRUIT_OF, FRUITS } from "./fruit.jsx";

function Service({ name }) {
  const [status, set] = useState("");
  async function check() {
    set("");
    try { set(await window.pywebview.api.readiness(name)); }
    catch { set("Check failed. Restart " + name + " and try again."); }
  }
  useEffect(() => { check(); }, []);
  return <div className="service"><strong>{name}</strong>
    <span className={status === "Ready" ? "good" : status ? "attention" : "muted"}>{status || "Checking…"}</span>
    <button disabled={!status} onClick={check} aria-label={"Check " + name}>Recheck</button></div>;
}

function Workspace({ name, pick }) {
  const [info, set] = useState(null);
  useEffect(() => { window.pywebview.api.overview(name).then(set).catch(() => set({error:true})); }, [name]);
  return <button className="workspace" disabled={info?.error} onClick={() => pick(name)}>
    <strong>{FRUIT_OF[info?.purpose] && <Fruit id={FRUIT_OF[info.purpose]} size={22}/>}{name}</strong>
    {!info ? "Loading…" : info.error ? "Check workspace.json" : <>
      <span>{FRUITS[FRUIT_OF[info.purpose]].name} · {info.isolation === "folder" ? "Sandbox off" : "Sandbox on"}</span>
      <span className="muted">{info.last ? "Last run " + new Date(info.last*1000).toLocaleString() : "No runs yet"}</span>
    </>}
  </button>;
}

export function Home({ names, home, pick, create }) {
  const [templates, setTemplates] = useState([]);
  useEffect(() => { window.pywebview.api.templates().then(setTemplates); }, []);
  function start(template) {
    const name = FRUITS[template.id].name;
    let free = name;
    for (let n = 2; names.some(x => x.toLowerCase() === free.toLowerCase()); n++) free = name + "-" + n;
    create({ template: { ...template, name: free } });
  }
  return <main className="home">
    <h2>Pick a fruit to start</h2>
    <div className="cards fruits">{templates.map(t =>
      <button key={t.id} className="workspace" disabled={!t.ready} onClick={() => start(t)}>
        <Fruit id={t.id}/>
        <strong>{FRUITS[t.id].name}</strong>
        <span>{t.title}{!t.ready && " · Coming next"}</span>
        <span className="muted">{t.about}</span>
      </button>)}</div>
    <div className="heading"><h2>Your workspaces</h2><button onClick={() => create({})}>Set one up by hand</button></div>
    {!home ? "Finding workspaces…" : names.length ?
      <div className="cards">{names.map(name => <Workspace key={name} name={name} pick={pick}/>)}</div> :
      <p className="muted">None yet. Each fruit you start is saved here.</p>}
    <h2>Local services</h2>
    <Service name="Ollama"/><Service name="Sandbox"/>
    <p className="muted">Workspace location · <code>{home}</code></p>
  </main>;
}
