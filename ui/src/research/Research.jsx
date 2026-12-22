import { useEffect, useRef, useState } from "react";
import { initial, update, Progress, Reading } from "./Reading.jsx";
import { Papers } from "./Papers.jsx";
import "./research.css";

export async function request(method, ...args) {
  const api = window.pywebview.api;
  if (!api[method]) throw new Error("This research feature is not available yet.");
  return api[method](...args);
}

// The person's own PDFs and notes. Counted again when they come back from Explorer.
function Library({ ws }) {
  const [files, setFiles] = useState(null);
  const [error, setError] = useState("");
  const look = show => request("research_library", ws, show).then(names => { setFiles(names); setError(""); }, e => setError(e.message));
  useEffect(() => {
    const again = () => look(false);
    again();
    window.addEventListener("focus", again);
    return () => window.removeEventListener("focus", again);
  }, [ws]);
  return <div className="library">
    <button onClick={() => look(true)}>Open library folder</button>
    <span className="muted" role="status">{files && (files.length === 1 ? "1 file" : files.length + " files")}</span>
    {error && <span className="bad" role="alert">{error}</span>}
  </div>;
}

function Services({ ws }) {
  const [services, setServices] = useState(null);
  const [error, setError] = useState("");
  async function check() {
    setServices(null);
    setError("");
    try { setServices(await request("research_services")); }
    catch (e) { setError(e.message); }
  }
  useEffect(() => { check(); }, []);
  return <section className="services">
    <div className="research-row">
      <h3>Search services</h3>
      <button onClick={check} disabled={!services && !error}>Check again</button>
    </div>
    {services?.length > 0 && <p className="muted">Ready services are set up. Paper searches check internet access when you ask.</p>}
    {error ? <p role="alert">{error}</p> : !services ? <p role="status">Checking services…</p> :
      !services.length ? <p>No search services configured. Check your research setup.</p> :
      services.map(s => <div className="service" key={s.id}>
        <strong>{s.label}</strong>
        <span className={s.state === "ready" ? "good" : "attention"}>
          {{ ready: "Ready", off: "Off", error: "Unavailable" }[s.state]}
        </span>
        <span className="muted">{s.hint}</span>
        {s.id === "library" && <Library ws={ws}/>}
      </div>)}
  </section>;
}

const modes = { quick: "Quick answer", deep: "Deep research", review: "Literature review" };

function Reports({ ws, choose, dismiss }) {
  const dialog = useRef(null);
  const [items, setItems] = useState(null);
  const [query, setQuery] = useState("");
  const [error, setError] = useState("");
  const [opening, setOpening] = useState(false);
  useEffect(() => {
    dialog.current.showModal();
    dialog.current.querySelector("input").focus();
    request("research_reports", ws).then(setItems, e => setError(e.message));
  }, [ws]);

  async function open(id) {
    setOpening(true);
    setError("");
    try {
      const report = await request("research_report", ws, id);
      if (dialog.current?.open) choose(report);
    } catch (e) {
      setOpening(false);
      setError(e.message);
    }
  }

  const matches = items?.filter(row => row.title.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase()));
  return <dialog ref={dialog} className="reports" aria-label="Past reports" onClose={dismiss}>
    <div className="research-row">
      <h2>Past reports</h2>
      <button onClick={() => dialog.current.close()}>Close</button>
    </div>
    <input autoFocus type="search" aria-label="Search reports by title" placeholder="Search by title"
      value={query} onChange={e => setQuery(e.target.value)}
      onKeyDown={e => { if (e.key === "Enter" && !opening && matches?.length) open(matches[0].id); }}/>
    {error && <p className="bad" role="alert">{error}</p>}
    {(!items && !error || opening) && <p role="status">{opening ? "Opening report…" : "Finding reports…"}</p>}
    {matches?.length === 0 && <p>{items.length ? "No matching titles. Try fewer words." : "No reports yet. Ask a question to start one."}</p>}
    {matches?.map(item => <button className="report-item" disabled={opening} key={item.id} onClick={() => open(item.id)}>
      <strong>{item.title}</strong>
      <span className="muted">{modes[item.mode]} · {item.status} · {new Date(item.updated * 1000).toLocaleString()}</span>
    </button>)}
  </dialog>;
}

function ExportReport({ ws, report, dismiss }) {
  const dialog = useRef(null);
  const preview = useRef(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  useEffect(() => { dialog.current.showModal(); }, []);

  async function copy(format, label) {
    setBusy(true);
    setError("");
    preview.current.hidden = true;
    setNotice("Preparing " + label + "…");
    try {
      const value = await request("research_export", ws, report.id, format);
      if (!dialog.current?.open) return;
      if (!value.trim()) throw new Error("There is no " + label + " text to copy for this report.");
      const field = preview.current;
      field.value = value;
      field.hidden = false;
      try {
        await navigator.clipboard.writeText(value);
      } catch {
        // WebView2 can load the inlined page without the async clipboard API.
        if (!dialog.current?.open) return;
        field.focus();
        field.select();
        if (!document.execCommand("copy")) throw new Error("Press Ctrl+C to copy the selected text.");
      }
      setNotice("Copied " + label + " to the clipboard.");
    } catch (e) {
      setNotice("");
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  return <dialog ref={dialog} className="reports" aria-label="Export report" onClose={dismiss}>
    <div className="research-row">
      <h2>Export report</h2>
      <button onClick={() => dialog.current.close()}>Close</button>
    </div>
    <p>{report.title}</p>
    <div className="research-row">
      <button disabled={busy} onClick={() => copy("markdown", "Markdown")}>Copy Markdown</button>
      <button disabled={busy} onClick={() => copy("bibtex", "BibTeX")}>Copy BibTeX</button>
    </div>
    <p role="status">{notice}</p>
    {error && <p role="alert" className="bad">{error}</p>}
    <textarea className="mono" aria-label="Export text" ref={preview} readOnly hidden rows={8}/>
  </dialog>;
}

export function Research({ ws, hidden, busy, setBusy, active }) {
  const [mode, setMode] = useState("quick");
  const [text, setText] = useState("");
  const [exporting, setExporting] = useState(false);
  const [browsing, browse] = useState(false);
  const [revision, resetReading] = useState(0);
  const [work, setWork] = useState(initial);
  const [question, setQuestion] = useState("");
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");
  const [part, setPart] = useState("questions");
  const input = useRef(null);
  const running = status === "running" || status === "stopping";

  useEffect(() => {
    if (!hidden) input.current?.focus();
  }, [hidden]);

  function show(report) {
    browse(false);
    setWork(report ? update(initial, { type: "report", report }) : initial);
    setQuestion(report?.title || "");
    setStatus(report?.status || "");
    setError("");
    setText("");
    if (report) setMode(report.mode);
    resetReading(i => i + 1);
    requestAnimationFrame(() => input.current?.focus());
  }

  function release(state, message = "") {
    active.current = null;
    setBusy(false);
    setStatus(state);
    setError(message);
    requestAnimationFrame(() => input.current?.focus({ preventScroll: true }));
  }

  async function stop() {
    const run = active.current;
    if (!run || run.stopping) return;
    run.stopping = true;
    setStatus("stopping");
    try {
      const id = await run.start;
      if (active.current === run) await request("stop_run", id);
    } catch (e) {
      if (active.current !== run) return;
      run.stopping = false;
      setStatus("running");
      setError(e.message);
    }
  }

  async function ask(e) {
    e.preventDefault();
    const prompt = text.trim();
    if (busy || active.current || !prompt) return;
    setBusy(true);
    setError("");
    setStatus("running");
    setWork({ ...initial, report: work.report, sources: work.report?.sources ?? [], pending: true });
    resetReading(i => i + 1);
    setQuestion(prompt);
    const run = {
      early: [],
      receive(msg) {
        if (!run.id) return run.early.push(msg);
        if (active.current !== run || msg.run !== run.id) return;
        if (msg.kind === "research") setWork(w => update(w, msg.event));
        if (msg.kind === "finished") release(msg.status, msg.error);
      },
    };
    // Python can emit events before the promise returns the run id.
    active.current = run;
    try {
      run.start = request("research_start", ws, prompt, mode, work.report?.id ?? "");
      run.id = await run.start;
      setText("");
      run.early.forEach(run.receive);
      run.early = [];
    } catch (e) {
      setWork(work);
      setQuestion(question);
      release(status, e.message);
    }
  }

  useEffect(() => {
    if (!running) return;
    function shortcut(e) {
      if (e.key === "Escape" && !e.isComposing && !document.querySelector(".backdrop")) stop();
    }
    window.addEventListener("keydown", shortcut);
    return () => window.removeEventListener("keydown", shortcut);
  }, [running]);

  const switcher = <div className="parts" role="group" aria-label="Part of research">
    {Object.entries({ questions: "Questions", papers: "Papers" }).map(([id, label]) =>
      <button key={id} aria-pressed={part === id} disabled={busy} onClick={() => setPart(id)}>{label}</button>)}
  </div>;

  return <>
  <Papers ws={ws} hidden={hidden || part !== "papers"} busy={busy} setBusy={setBusy} active={active} switcher={switcher}/>
  <main className="research" hidden={hidden || part !== "questions"} aria-label={"Research in " + ws}>
    <div className="research-bar research-row">
      {switcher}
      {question && <button disabled={busy} onClick={() => show(null)}>New report</button>}
      <button disabled={busy} onClick={() => browse(true)}>Past reports</button>
      {work.report && <button disabled={busy} onClick={() => setExporting(true)}>Export</button>}
      {question && <Progress status={status} work={work}/>}
    </div>
    {exporting && <ExportReport ws={ws} report={work.report} dismiss={() => setExporting(false)}/>}
    {browsing && <Reports ws={ws} choose={show} dismiss={() => browse(false)}/>}
    <div className="research-body">
      {question ? <Reading key={revision} open={url => request("open_external", url)} work={work} question={question} running={running} library={<Library ws={ws}/>}/> :
      <div className="research-scroll" tabIndex={0}>
        <div className="research-intro">
          <h2>What would you like to find out?</h2>
          <p>Ask about a finding, compare methods or review the literature on a topic.
            Open a citation to read the passage behind a claim.</p>
          <Services ws={ws}/>
        </div>
      </div>}
    </div>
    <form className="composer" onSubmit={ask}>
      {error && <p className="bad" role="alert">{error}</p>}
      <textarea ref={input} maxLength={4000} aria-label="Research question" rows={2} placeholder={work.report ? "Ask a follow-up about this report" : "Ask a research question"}
        value={text} readOnly={running} onChange={e => setText(e.target.value)}
        onKeyDown={e => {
          if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault();
            if (!running) e.currentTarget.form.requestSubmit();
          }
        }} />
      <div className="research-row">
        <select aria-label="Research mode" disabled={running} value={mode} onChange={e => setMode(e.target.value)}>
          {Object.entries(modes).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
        </select>
        <small className="muted">{running ? "Esc to stop" : "Enter to ask · Shift+Enter for a new line"}</small>
        {running ? <button type="button" onClick={stop} disabled={status === "stopping"}>Stop</button> :
          <button type="submit" className="primary" disabled={busy || !text.trim()}>{work.report ? "Ask follow-up" : "Ask"}</button>}
      </div>
    </form>
  </main>
  </>;
}
