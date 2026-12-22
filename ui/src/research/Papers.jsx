import { useEffect, useRef, useState } from "react";
import { ClaimsWithPassages, SourceList } from "./Reading.jsx";
import { request } from "./Research.jsx";

const openLink = url => request("open_external", url);

const marks = { waiting: "Not started", running: "Working", done: "Done", stopped: "Stopped", failed: "Failed" };
const states = { ...marks, waiting: "Waiting for you" };
const shapes = { study: "My own study", review: "Literature review" };
const kinds = { sources: "From published sources", notes: "From my notes", text: "From the paper itself" };

function Skills({ all, chosen, choose, ws }) {
  const [query, setQuery] = useState("");
  const [error, setError] = useState("");
  const words = query.trim().toLocaleLowerCase();
  // The person's many Claude skills would bury the few built in ones, so those show only in a search or when chosen.
  const shown = all.filter(s => chosen.includes(s.id) || (words ? (s.id + " " + s.description).toLocaleLowerCase().includes(words) : s.where !== "Claude"));
  return <fieldset>
    <legend>Skills</legend>
    <div className="research-row">
      <input type="search" aria-label="Search skills" placeholder={"Search " + all.length + " skills"} value={query} onChange={e => setQuery(e.target.value)}/>
      <button type="button" onClick={() => request("skills_folder", ws).catch(e => setError(e.message))}>Open skills folder</button>
    </div>
    {error && <p className="bad" role="alert">{error}</p>}
    {shown.slice(0, 12).map(s => <label className="skill" key={s.id}>
      <input type="checkbox" checked={chosen.includes(s.id)}
        onChange={e => choose(e.target.checked ? [...chosen, s.id] : chosen.filter(id => id !== s.id))}/>
      <span><strong>{s.id}</strong> <span className="muted">{s.where}. {s.description.slice(0, 140)}</span></span>
    </label>)}
    {shown.length > 12 && <p className="muted">{shown.length - 12} more. Search to narrow the list.</p>}
    {chosen.length > 3 && <p className="attention">The local model has little room. With more than 3 skills, long ones are cut short.</p>}
  </fieldset>;
}

function Settings({ ws, choices, paper, save, cancel, busy }) {
  const [topic, setTopic] = useState("");
  const [shape, setShape] = useState("study");
  const [style, setStyle] = useState(paper?.style ?? "ieee-conference");
  const [notes, setNotes] = useState(paper?.notes ?? "");
  const [chosen, choose] = useState(paper?.skills ?? ["clear-academic-writing"]);
  const [authors, setAuthors] = useState(paper?.authors.length ? paper.authors : [{ name: "", affiliation: "", email: "" }]);
  const edit = (i, field, value) => setAuthors(authors.map((a, j) => j === i ? { ...a, [field]: value } : a));
  return <form className="paper-form" onSubmit={e => {
    e.preventDefault();
    save({ ...(paper ? {} : { topic, shape }), style, notes, authors, skills: chosen });
  }}>
    {!paper && <>
      <h2>Write a paper</h2>
      <p>You get an outline first. Nothing else is written until you have looked at it.</p>
      <label>Topic<textarea autoFocus required rows={2} maxLength={4000} value={topic} onChange={e => setTopic(e.target.value)}/></label>
      <label>Kind of paper<select value={shape} onChange={e => setShape(e.target.value)}>
        {Object.entries(shapes).map(([id, label]) => <option key={id} value={id}>{label}</option>)}</select></label>
    </>}
    <label>Format<select value={style} onChange={e => setStyle(e.target.value)}>
      {Object.entries(choices.styles).map(([id, label]) => <option key={id} value={id}>{label}</option>)}</select></label>
    <label>Your notes and results
      <textarea rows={8} maxLength={100000} value={notes} onChange={e => setNotes(e.target.value)}
        placeholder="What you did, with which data and settings, and what you measured"/></label>
    <p className="muted">Your method and results come only from these notes. What they do not say becomes a marked gap.</p>
    <fieldset><legend>Authors</legend>
      {authors.map((a, i) => <div className="research-row" key={i}>
        <input aria-label={"Name of author " + (i + 1)} placeholder="Name" value={a.name} onChange={e => edit(i, "name", e.target.value)}/>
        <input aria-label={"Affiliation of author " + (i + 1)} placeholder="University or company" value={a.affiliation} onChange={e => edit(i, "affiliation", e.target.value)}/>
        <input aria-label={"Email of author " + (i + 1)} placeholder="Email" value={a.email} onChange={e => edit(i, "email", e.target.value)}/>
      </div>)}
      <button type="button" onClick={() => setAuthors([...authors, { name: "", affiliation: "", email: "" }])}>Add author</button>
    </fieldset>
    <Skills ws={ws} all={choices.skills} chosen={chosen} choose={choose}/>
    <div className="research-row">
      <button className="primary" disabled={busy}>{paper ? "Save" : "Make the outline"}</button>
      {cancel && <button type="button" onClick={cancel}>Cancel</button>}
    </div>
  </form>;
}

function Outline({ paper, save, busy }) {
  const [title, setTitle] = useState(paper.title);
  const [sections, setSections] = useState(paper.sections);
  const change = (i, value) => setSections(sections.map((s, j) => j === i ? { ...s, ...value } : s));
  const move = (i, by) => { const next = [...sections]; next.splice(i + by, 0, next.splice(i, 1)[0]); setSections(next); };
  const add = () => {
    const id = "s" + (1 + Math.max(0, ...sections.map(s => Number(s.id.slice(1)))));
    setSections([...sections, { id, title: "", kind: "sources", points: [], skills: paper.skills, blocks: [], notes: [] }]);
  };
  return <form className="paper-form" onSubmit={e => { e.preventDefault(); save({ title, sections }); }}>
    <h2>Outline</h2>
    <p>Change anything you like. Each question becomes one paragraph.</p>
    <label>Title<input value={title} required onChange={e => setTitle(e.target.value)}/></label>
    {sections.map((s, i) => <fieldset key={s.id}>
      <legend>Section {i + 1}</legend>
      <div className="research-row">
        <input required aria-label={"Title of section " + (i + 1)} value={s.title} onChange={e => change(i, { title: e.target.value })}/>
        <select aria-label={"What section " + (i + 1) + " is written from"} value={s.kind} onChange={e => change(i, { kind: e.target.value })}>
          {Object.entries(kinds).map(([id, label]) => <option key={id} value={id}>{label}</option>)}</select>
        <button type="button" disabled={!i} onClick={() => move(i, -1)}>Up</button>
        <button type="button" disabled={i === sections.length - 1} onClick={() => move(i, 1)}>Down</button>
        <button type="button" disabled={sections.length < 2} onClick={() => setSections(sections.filter(x => x !== s))}>Remove</button>
      </div>
      {s.kind !== "text" && <label>Questions, one on each line
        <textarea rows={Math.max(3, s.points.length + 1)} value={s.points.map(p => p.question).join("\n")}
          onChange={e => change(i, { points: e.target.value.split("\n").map(q => s.points.find(p => p.question === q) ?? { question: q, search: "", sources: [] }) })}/></label>}
    </fieldset>)}
    <div className="research-row">
      <button type="button" onClick={add}>Add section</button>
      <button className="primary" disabled={busy}>Save and write the paper</button>
    </div>
  </form>;
}

function SectionView({ ws, paper, section, draft, busy, saveText, again }) {
  const [text, setText] = useState(null);
  const [error, setError] = useState("");
  const phase = paper.phases.find(p => p.id === section.id);
  return <article className="turn">
    <div className="research-row">
      <h2>{section.title}</h2>
      <button disabled={busy} onClick={() => request("paper_text", ws, paper.id, section.id).then(setText, e => setError(e.message))}>Edit text</button>
      <button disabled={busy} onClick={() => again(section.id)}>Write again</button>
    </div>
    {error && <p className="bad" role="alert">{error}</p>}
    {text !== null ? <form className="paper-form" onSubmit={async e => { e.preventDefault(); if (await saveText(section.id, text)) setText(null); }}>
      <textarea autoFocus aria-label={"Text of " + section.title} rows={16} value={text} onChange={e => setText(e.target.value)}/>
      <p className="muted">Cite a source with its number, like [2]. Your own text is not checked.</p>
      <div className="research-row"><button className="primary" disabled={busy}>Save text</button><button type="button" onClick={() => setText(null)}>Cancel</button></div>
    </form> : phase?.status === "running" ? <><strong className="attention">Draft · Not checked yet</strong><p className="draft">{draft || "Starting…"}</p></> :
      section.blocks.length ? <>{section.blocks.map((b, i) => b.type === "heading" ? <h3 key={i}>{b.text}</h3> : <ClaimsWithPassages key={i} block={b} sources={paper.sources} open={openLink}/>)}
        {section.blocks.some(b => b.claims.some(c => c.mark === "unsupported")) && <p className="muted">Unsupported sentences are left out of the paper's files.</p>}</> :
        <p className="muted">Not written yet.</p>}
    {section.notes.map((n, i) => <p className="muted" key={i}>{n}</p>)}
  </article>;
}

export function Papers({ ws, hidden, busy, setBusy, active, switcher }) {
  const [choices, setChoices] = useState(null);
  const [items, setItems] = useState([]);
  const [paper, setPaper] = useState(null);
  const [view, setView] = useState("list"); // list, new, settings, outline, or a phase id
  const [stage, setStage] = useState("");
  const [draft, setDraft] = useState("");
  const [running, setRunning] = useState(false);
  const [error, setError] = useState("");
  const main = useRef(null);

  const refresh = () => request("papers", ws).then(setItems, e => setError(e.message));
  useEffect(() => {
    if (hidden) return;
    refresh();
    request("paper_choices", ws).then(setChoices, e => setError(e.message));
  }, [ws, hidden]);
  useEffect(() => { main.current?.scrollTo(0, 0); }, [view]);

  async function start(method, ...args) {
    if (busy || active.current) return;
    setBusy(true); setRunning(true); setError(""); setStage("Starting…"); setDraft("");
    const run = {
      early: [],
      receive(msg) {
        if (!run.id) return run.early.push(msg);
        if (active.current !== run || msg.run !== run.id) return;
        if (msg.kind === "paper") {
          const e = msg.event;
          if (e.type === "stage") setStage(e.detail + (e.total ? " · " + e.done + " of " + e.total : ""));
          if (e.type === "text") setDraft(d => d + e.text);
          if (e.type === "paper") {
            setPaper(e.paper);
            const now = e.paper.phases.find(p => p.status === "running");
            if (now) { setView(now.id); setDraft(""); }
          }
        }
        if (msg.kind === "finished") {
          active.current = null;
          setBusy(false); setRunning(false); setStage("");
          setError(msg.error || "");
          setView(v => v === "outline" || v === "new" ? "outline" : v);
          refresh();
        }
      },
    };
    active.current = run;
    try {
      run.id = await request(method, ws, ...args);
      run.early.forEach(run.receive);
      run.early = [];
    } catch (e) {
      active.current = null;
      setBusy(false); setRunning(false); setStage(""); setError(e.message);
    }
  }
  const go = (again = "") => start("paper_run", paper.id, again);
  async function edit(what, value) {
    setError("");
    try { setPaper(await request("paper_edit", ws, paper.id, what, value)); return true; }
    catch (e) { setError(e.message); return false; }
  }
  const act = (method, ...args) => request(method, ws, ...args).catch(e => setError(e.message));
  const stop = () => active.current?.id && request("stop_run", active.current.id).catch(e => setError(e.message));

  const section = paper?.sections.find(s => s.id === view);
  const left = paper?.phases.some(p => p.status !== "done");
  const gaps = paper?.sections.reduce((n, s) => n + s.blocks.reduce((m, b) => m + b.claims.filter(c => c.text.startsWith("[TO FILL")).length, 0), 0);
  return <main className="research" hidden={hidden} aria-label={"Papers in " + ws}>
    <div className="research-bar research-row">
      {switcher}
      {paper && <button disabled={busy} onClick={() => { setPaper(null); setView("list"); setError(""); refresh(); }}>All papers</button>}
      {paper && !running && <button disabled={busy} onClick={() => setView("settings")}>Notes and format</button>}
      {running && <button onClick={stop}>Stop</button>}
      <span role="status" className="progress">{running ? stage : ""}</span>
    </div>
    {error && <p className="bad pad" role="alert">{error}</p>}
    <div className="research-body">
      {paper && <nav className="phases" aria-label="Phases">
        <strong>{paper.title}</strong>
        {paper.phases.map((p, i) => <button key={p.id} aria-current={view === p.id ? "step" : undefined} onClick={() => setView(p.id)}>
          <span>{i + 1}. {p.title}</span>
          <span className={p.status === "done" ? "good" : p.status === "failed" ? "bad" : p.status === "waiting" ? "muted" : "attention"}>{marks[p.status]}</span>
        </button>)}
        {!running && left && paper.sections.length > 0 && <button className="primary" disabled={busy} onClick={() => go()}>Continue</button>}
      </nav>}
      <div className="research-scroll" ref={main} tabIndex={0}>
        <div className="reading">
          {view === "list" && <>
            <div className="research-row"><h2>Papers</h2><button className="primary" disabled={busy || !choices} onClick={() => setView("new")}>New paper</button></div>
            {!items.length && <p className="muted">No papers yet. CitrusDesk writes one in phases: outline, sources, sections, abstract, then the files.</p>}
            {items.map(p => <button className="report-item" key={p.id} disabled={busy} onClick={() =>
              request("paper", ws, p.id).then(x => { setPaper(x); setView(x.sections.length ? "outline" : "settings"); }, e => setError(e.message))}>
              <strong>{p.title}</strong>
              <span className="muted">{choices?.styles[p.style] ?? p.style} · {states[p.status]} · {new Date(p.updated * 1000).toLocaleString()}</span>
            </button>)}
          </>}
          {view === "new" && choices && <Settings ws={ws} choices={choices} busy={busy} cancel={() => setView("list")} save={s => start("paper_start", s)}/>}
          {view === "settings" && paper && choices && <><h2>Notes and format</h2><Settings key={paper.id} ws={ws} choices={choices} paper={paper} busy={busy}
            save={async s => { if (await edit("settings", s)) setView("outline"); }}/></>}
          {view === "outline" && paper && (running || !paper.sections.length ? <p>{running ? stage : "The outline is not made yet."}</p> :
            <Outline key={paper.updated} paper={paper} busy={busy} save={async o => { if (await edit("outline", o)) go(); }}/>)}
          {view === "sources" && paper && <><h2>Sources</h2>{paper.search_notes.map((n, i) => <p className="attention" key={i}>{n}</p>)}
            <p className="muted">{paper.sources.length ? "Only these can be cited." : "None yet."}</p><SourceList items={paper.sources} open={openLink}/></>}
          {section && <SectionView key={section.id + paper.id} ws={ws} paper={paper} section={section} draft={draft} busy={busy}
            again={id => go(id)} saveText={(id, text) => edit("section", { id, text })}/>}
          {view === "abstract" && paper && <><div className="research-row"><h2>Abstract</h2><button disabled={busy} onClick={() => go("abstract")}>Write again</button></div>
            <p>{paper.abstract || "Not written yet."}</p>{paper.keywords.length > 0 && <p className="muted">Keywords: {paper.keywords.join(", ")}</p>}
            {paper.abstract_notes.map((n, i) => <p className="muted" key={i}>{n}</p>)}</>}
          {view === "files" && paper && <><h2>LaTeX and PDF</h2>
            <p>{choices?.styles[paper.style]}</p>
            {paper.phases.at(-1).status !== "done" ? <p className="muted">The files are made last.</p> : <>
              <p className={paper.problem ? "attention" : "good"}>{paper.problem || "The PDF is ready."}</p>
              <div className="research-row">{!paper.problem && <button className="primary" onClick={() => act("paper_open", paper.id, "pdf")}>Open PDF</button>}
                <button onClick={() => act("paper_open", paper.id, "folder")}>Open folder</button></div></>}
            {gaps > 0 && <p className="attention">{gaps} {gaps === 1 ? "gap needs" : "gaps need"} your own information. Look for [TO FILL] in the sections.</p>}
            <p className="muted">Read the whole paper before you use it. The checks are done by a small model and can be wrong. Your name is on it, and most publishers ask you to say that AI wrote text.</p></>}
        </div>
      </div>
    </div>
  </main>;
}
