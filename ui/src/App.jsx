import { ReactFlowProvider } from "@xyflow/react";
import { useEffect, useRef, useState } from "react";
import { diagnostic, labelCatalog } from "./labels.js";
import { Research } from "./research/Research.jsx";
import { Home } from "./Home.jsx";
import { Logo } from "./Logo.jsx";
import { SandboxSwitch } from "./SandboxSwitch.jsx";
import { Canvas } from "./canvas/Canvas.jsx";
import { advance, empty, Clock, Monitor } from "./Run.jsx";
import { WorkspaceForm } from "./WorkspaceForm.jsx";
import { Terminal } from "./Terminal.jsx";

// Everything the page knows comes from Python through window.pywebview.api.
// All text from runs (model output, tool text) is shown as plain text: React escapes it,
// and nothing here renders HTML.
const api = () => window.pywebview.api;

function describe(req) {
  if (req.type === "tool_approval") return { title: `${req.tool} wants to run: ${req.summary}`, detail: JSON.stringify(req.args, null, 2) };
  if (req.type === "approval") return { title: req.prompt, detail: JSON.stringify(req.proposal, null, 2) };
  return { title: req.summary, detail: typeof req.command === "string" ? req.command : JSON.stringify(req.command, null, 2) };
}

function ApprovalDialog({ item, stop, onAnswer }) {
  const req = item.request;
  const { title, detail } = describe(req);
  const oneTime = req.one_time || ["high", "critical"].includes(req.level);
  return (
    <div className="backdrop">
      <div className="dialog" role="dialog" aria-modal="true" aria-labelledby="dlg-title">
        {req.level && <span className={`level ${req.level}`}>{req.level}</span>}
        <h2 id="dlg-title">{title}</h2>
        <pre>{detail}</pre>
        {req.reasons?.length > 0 && <ul>{req.reasons.map((r, i) => <li key={i}>{r}</li>)}</ul>}
        <div className="buttons">
          <button onClick={stop}>Stop run</button>
          <button autoFocus={oneTime} onClick={() => onAnswer({ decision: "rejected" })}>Reject</button>
          {!oneTime && item.kind === "interrupt" && req.type === "tool_approval" && (
            <button onClick={() => onAnswer({ decision: "approved", always: true })}>Always allow this tool</button>
          )}
          <button className="primary" autoFocus={!oneTime} onClick={() => onAnswer({ decision: "approved" })}>Approve once</button>
        </div>
      </div>
    </div>
  );
}

function SaveMessage({ result }) {
  if (!result) return null;
  if (!result.ok) return <div className="note bad"><strong>Not saved:</strong><ul>{result.issues.map((i, k) => <li key={k}>{diagnostic(i)}</li>)}</ul></div>;
  const lines = [
    ...result.not_ready.map((i) => `Not ready to run: ${i}`),
    ...result.missing_credentials.map((n) => `Missing credential "${n}": run  citrusdesk credential set ${n}`),
  ];
  return <div className={`note ${lines.length ? "warn" : ""}`}><strong>Saved.</strong>{lines.length > 0 && <ul>{lines.map((l, k) => <li key={k}>{diagnostic(l)}</li>)}</ul>}</div>;
}

export default function App() {
  const [theme, setTheme] = useState("system");
  useEffect(() => { document.documentElement.dataset.theme = theme; }, [theme]);
  const [ready, setReady] = useState(false);
  const [version, setVersion] = useState("");
  const [catalog, setCatalog] = useState(null);
  const [workspaces, setWorkspaces] = useState([]);
  const [home, setHome] = useState("");
  const [ws, setWs] = useState("");
  const researchRun = useRef(null);
  const [view, setView] = useState(null);
  const research = view?.purpose === "research";
  const inChat = research && view.chat;
  const terminal = view?.purpose === "terminal";
  useEffect(() => {
    if (!ws) return;
    let active = true;
    api().overview(ws).then(({ purpose }) => {
      if (active) setView({ purpose, chat: true, opened: false });
    }, e => { if (active) setStatus(e.message); });
    return () => { active = false; };
  }, [ws]);
  const [data,setData]=useState(empty);
  const [history,setHistory]=useState(null);
  async function browse() {
    setHistory("loading");
    try { setHistory(await api().history(ws)); }
    catch(e) { setHistory(null); setStatus(e.message); }
  }
  async function replay(item) {
    try {
      const events=await api().history(ws,item.id);
      const restored=events.reduce(advance,empty());
      try {
        const rows=await api().metrics(ws,item.id);
        if(rows.length && rows.length>=restored.rows.length) restored.rows=rows;
      } catch { setSaved({ok:true,not_ready:["Metrics unavailable. Showing logged events."],missing_credentials:[]}); }
      setData(restored);
      setStatus("Past run · "+item.status+(item.error?" · "+item.error:""));
      setHistory(null);
    } catch(e) { setStatus(e.message); setHistory(null); }
  }
  const [runId,setRunId]=useState("");
  const [busy,setBusy]=useState(false);
  async function stop() {
    setStatus("Stopping…");
    try { await api().stop_run(runId); }
    catch(e) { setStatus(e.message); }
  }
  const [pending, setPending] = useState([]); // approvals waiting for an answer
  const [answers, setAnswers] = useState({}); // interrupt id -> answer, for the paused run
  const [status, setStatus] = useState("");
  const [saved, setSaved] = useState(null);
  const [form, setForm] = useState(null); // null, {} for a new workspace, or a workspace's settings

  useEffect(() => {
    window.__citrusdesk_event = (msg) => {
      if (["research", "paper", "finished"].includes(msg.kind) && researchRun.current) {
        researchRun.current.receive(msg);
        return;
      }
      if (msg.kind === "event") {
        setData(d=>advance(d,msg.event));
      } else if (msg.kind === "prompt") {
        setPending((p) => [...p, { kind: "prompt", id: msg.id, request: msg.request }]);
      } else if (msg.kind === "waiting") {
        setStatus("waiting for you");
        setPending((p) => [...p, ...msg.interrupts.map((i) => ({ kind: "interrupt", id: i.id, run: msg.run, total: msg.interrupts.length, request: i.value }))]);
      } else if (msg.kind === "finished") {
        setBusy(false);
        setRunId("");
        setPending([]);
        setAnswers({});
        setData(d=>({...d,end:Date.now()/1000,nodes:Object.fromEntries(Object.entries(d.nodes).map(([id,n])=>
          [id,n.state==="running" ? {...n,state:msg.status,end:Date.now()/1000,error:msg.error && diagnostic(msg.error)} : n]))}));
        setStatus(msg.status === "failed" ? `Run failed. Check the last box and local services. ${msg.error}` : msg.status);
      }
    };
    const start = async () => {
      setReady(true);
      setVersion(await api().version());
      setCatalog(labelCatalog(await api().catalog()));
      await refresh();
    };
    if (window.pywebview?.api?.version) start();
    else window.addEventListener("pywebviewready", start, { once: true });
  }, []);

  async function refresh() {
    const found = await api().list_workspaces();
    setHome(found.home);
    setWorkspaces(found.names);
  }

  const [dirty,setDirty]=useState(false);
  useEffect(()=>{ if(ready) api().unsaved(dirty); },[ready,dirty]);
  const [destination,ask]=useState(null);
  const pick = (name,discard=false) => {
    if(dirty && !discard) return ask(name);
    setView(null); setDirty(false); ask(null); setStatus(""); setWs(name); setSaved(null); setData(empty()); setRunId(""); };

  const [settingsVersion, setSettingsVersion] = useState(0); // the switch reads its state again after Settings
  const formDone = async (result) => {
    setForm(null);
    setSettingsVersion((n) => n + 1);
    await refresh();
    if (result.name !== ws) pick(result.name);
    else setView(v => ({ ...v, purpose: result.purpose, chat: v?.purpose === result.purpose ? v.chat : true }));
    if (result.sandbox && result.sandbox !== "ready") setStatus(`sandbox not ready: ${result.sandbox}`);
  };

  const openSettings = async () => {
    setBusy(true);
    setStatus("Checking workspace settings…"); // the sandbox check can take a few seconds while WSL starts
    try {
      setForm(await api().workspace_settings(ws));
      setBusy(false);
      setStatus("");
    } catch (e) {
      setBusy(false);
      setStatus(`error: ${e.message ?? e}`);
    }
  };

  const run = async (text) => {
    setBusy(true);
    setSaved(null);
    setRunId("");
    setData({...empty(),start:Date.now()/1000});
    setStatus("running");
    try {
      setRunId(await api().start_run(ws, text));
    } catch (e) {
      setBusy(false);
      setData(empty());
      setStatus(`error: ${e.message ?? e}`);
    }
  };

  const answer = async (item, value) => {
    setPending((p) => p.slice(1));
    if (item.kind === "prompt") {
      await api().answer_prompt(item.id, value.decision);
      return;
    }
    // One run pauses at a time; it resumes once every one of its pauses has an answer.
    const all = { ...answers, [item.id]: value };
    if (Object.keys(all).length < item.total) {
      setAnswers(all);
      return;
    }
    setAnswers({});
    setStatus("running");
    await api().resume_run(item.run, all);
  };

  if (!ready || !catalog) return <p className="muted pad">Starting…</p>;
  return (
    <div className="app">
      <div className="surface" inert={!!(form || history || pending.length || destination!==null)}>
      <header>
        <Logo />
        <h1>CitrusDesk</h1>
        {dirty ? <strong className="attention">Unsaved</strong> : !ws && <span className="muted">v{version}</span>}
        {workspaces.length > 0 && (
          <select disabled={busy} value={ws} onChange={(e) => pick(e.target.value)} aria-label="Workspace">
            <option value="">Home</option>
            {workspaces.map((w) => <option key={w}>{w}</option>)}
          </select>
        )}
        {ws && <button disabled={busy} onClick={() => pick("")}>Home</button>}
        {ws && <SandboxSwitch ws={ws} version={settingsVersion} busy={busy} setBusy={setBusy} onStatus={setStatus} />}
        <select className="theme" aria-label="Theme" value={theme} onChange={e => setTheme(e.target.value)}>
          <option value="system">Windows theme</option><option value="light">Light</option><option value="dark">Dark</option>
        </select>
        {research && <button disabled={busy} onClick={() => setView({ ...view, opened: true, chat: !view.chat })}>
          {inChat ? "Open canvas" : "Research chat"}
        </button>}
        {ws && !inChat && !terminal && <button onClick={browse} disabled={busy}>History</button>}
        {ws && <button onClick={openSettings} disabled={busy}>Settings</button>}
        {!inChat && data.start && <Clock busy={busy} data={data}/>}
        {busy && runId && <button disabled={!runId} onClick={stop}>Stop</button>}
        <span className="muted" role="status">{diagnostic(status)}</span>
      </header>
      {!ws && <Home names={workspaces} home={home} pick={pick} create={setForm} />}
      {ws && !view && !status && <p className="pad muted">Opening workspace…</p>}
      {research && <Research key={ws} ws={ws} hidden={!inChat} busy={busy} setBusy={setBusy} active={researchRun} />}
      {terminal && <Terminal key={ws} ws={ws}/>}
      {ws && view && !terminal && (!research || view.opened) && (
        <div className="canvas-view" hidden={inChat}>
        <ReactFlowProvider>
          <Canvas onDirty={setDirty} key={ws} ws={ws} theme={theme} catalog={catalog} status={data.nodes} monitor={data.start && <Monitor key={data.start} data={data} busy={busy}/>} busy={busy} onRun={run} onMessage={setSaved} />
        </ReactFlowProvider>
        </div>
      )}
      {ws && !inChat && !terminal && (
        <section className="results">
          <SaveMessage result={saved} />
        </section>
      )}
      </div>
      {destination!==null && <div className="backdrop"><section className="dialog" role="alertdialog">
        <h2>Discard unsaved changes in {ws}?</h2>
        <div className="buttons"><button autoFocus onClick={()=>ask(null)}>Keep editing</button>
          <button onClick={()=>pick(destination,true)}>Discard changes</button></div>
      </section></div>}
      {history && <div className="backdrop"><section className="dialog" role="dialog" aria-label="Run history">
        <div className="heading"><h2>Runs in {ws}</h2><button autoFocus onClick={()=>setHistory(null)}>Close</button></div>
        {history==="loading" && <p>Reading run history…</p>}
        {!history.length && <p>No saved runs. Choose Save and run to record one.</p>}
        {Array.isArray(history) && history.map(item=><button className="history" key={item.id} onClick={()=>replay(item)}>
          {new Date(item.start*1000).toLocaleString()} · {item.status} · {item.id}
        </button>)}
      </section></div>}
      {form && <WorkspaceForm template={form.template} existing={form.name ? form : null} onDone={formDone} onCancel={() => setForm(null)} />}
      {pending.length > 0 && <ApprovalDialog key={pending[0].id} stop={stop} item={pending[0]} onAnswer={(v) => answer(pending[0], v)} />}
    </div>
  );
}
