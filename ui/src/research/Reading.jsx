import { useLayoutEffect, useRef, useState } from "react";

const stages = {
  plan: "Planning", search: "Searching", read: "Reading sources",
  write: "Writing draft", check: "Checking claims", gap: "Looking for missing evidence",
};

export const initial = { stage: null, questions: [], sources: [], draft: "", report: null };

export function update(state, event) {
  switch (event.type) {
    case "stage": return { ...state, stage: event };
    case "questions": return { ...state, questions: event.items };
    case "text": return { ...state, draft: state.draft + event.text };
    case "source": {
      const byNumber = new Map(state.sources.map(s => [s.n, s]));
      byNumber.set(event.source.n, event.source);
      return { ...state, sources: [...byNumber.values()] };
    }
    case "report": return { ...state, pending: false, report: event.report, sources: event.report.sources, draft: "" };
    default: return state;
  }
}

export function Progress({ work, status }) {
  const { stage } = work;
  const label = { stopped: "Stopped", stopping: "Stopping…", failed: "Research failed",
    done: "Research complete" }[status];
  return <div role="status" className="progress">
    {label || <span key={stage?.stage}>{stages[stage?.stage] || "Starting research…"}
      {stage?.done != null && stage.total != null && " · " + stage.done + " of " + stage.total}</span>}
  </div>;
}

function Mark({ claim }) {
  if (claim.mark === "supported") return null;
  const weak = claim.mark === "weak";
  return <span className={"mark " + (weak ? "attention" : "bad")}>
    <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.5">
      {weak ? <path d="M8 1 15 14H1Z M8 5v4 M8 10.5V12"/> :
        <><circle cx="8" cy="8" r="6.5"/><path d="m5 5 6 6m0-6-6 6"/></>}
    </svg>
    <strong>{weak ? "Weak" : "Unsupported"}</strong>
    <span>{claim.why || "No explanation was provided."}</span>
  </span>;
}

function Claims({ block, selection, inspect }) {
  return <p className="claims">{block.claims.map((claim, j) =>
    <span key={j} className={selection?.claim === claim ? "claim examining" : "claim"}>
      {claim.text}{claim.cites.map((n, k) =>
        <button key={k} className="cite" aria-label={"Read passage from source " + n}
          aria-pressed={selection?.claim === claim && selection.n === n}
          onClick={e => inspect(n, e.currentTarget, claim)}>{n}</button>)}
      <Mark claim={claim}/>{claim.mark === "supported" && " "}
    </span>)}</p>;
}

// For a paper: the passage opens right below its paragraph.
export function ClaimsWithPassages({ block, sources, open }) {
  const [selection, select] = useState(null);
  return <>
    <Claims block={block} selection={selection} inspect={(n, _, claim) => select({ n, claim })}/>
    {selection && <Passage key={selection.n} number={selection.n} back="Close passage" open={open}
      source={sources.find(s => s.n === selection.n)} close={() => select(null)}/>}
  </>;
}

export function SourceList({ items, open }) {
  const [n, select] = useState(null);
  return items.map(s => n === s.n ? <Passage key={s.n} number={n} back="Close passage" source={s} open={open} close={() => select(null)}/> :
    <button className="source-item" key={s.n} onClick={() => select(s.n)}><strong>[{s.n}] {s.title}</strong><Metadata source={s}/></button>);
}

function Turn({ turn, selection, inspect }) {
  return <article className="turn">
    <h2>{turn.question}</h2>
    {turn.blocks.map((block, i) => block.type === "heading" ? <h3 key={i}>{block.text}</h3> :
      <Claims key={i} block={block} selection={selection} inspect={inspect}/>)}
    {!turn.blocks.length && !turn.notes.length && <p className="muted">No checked answer was saved for this question. Try asking again.</p>}
    {turn.notes.map((note, i) => <p className="muted" key={i}>{note}</p>)}
  </article>;
}

function Draft({ text }) {
  // Only the section delimiter from the bridge has meaning. All content stays text.
  return <>
    <strong className="draft-label attention">Draft · Not checked yet</strong>
    {text.split(/^(?=## )/m).map((part, i) => {
      if (!part.startsWith("## ")) return <p className="draft" key={i}>{part}</p>;
      const [heading, ...rest] = part.split("\n");
      return <section key={i}><h3>{heading.slice(3)}</h3><p className="draft">{rest.join("\n")}</p></section>;
    })}
  </>;
}

function Metadata({ source }) {
  const details = [source.year, source.venue].filter(Boolean).join(" · ");
  return <span className="metadata muted">
    {source.authors.length > 0 && <span>{source.authors.join(", ")}</span>}
    {details && <span>{details}</span>}
  </span>;
}

function Passage({ source, number, close, open, back: label = "Back to sources" }) {
  const back = useRef(null);
  const [error, setError] = useState("");
  useLayoutEffect(() => { back.current.focus({ preventScroll: true }); }, []);
  return <section className="passage" onKeyDown={e => {
    if (e.key === "Escape") { e.stopPropagation(); close(); }
  }}>
    <button ref={back} onClick={close}>{label}</button>
    {!source ? <p role="alert">Source {number} is missing from this report.</p> : <>
      <h3>[{source.n}] {source.title}</h3>
      <Metadata source={source}/>
      <h4>Exact passage</h4>
      {source.passage ? <blockquote>{source.passage}</blockquote> : <p>No passage was saved.</p>}
      {source.doi && <p>DOI {source.doi}</p>}
      {source.url && <button title={source.url} onClick={() => open(source.url).catch(e => setError(e.message))}>Open source in browser</button>}
      {error && <p role="alert" className="bad">{error}</p>}
    </>}
  </section>;
}

export function Reading({ work, question, running, open, library }) {
  const [selection, select] = useState(null);
  const panel = useRef(null);
  const origin = useRef(null);
  const draft = useRef(null);
  useLayoutEffect(() => {
    if (draft.current) draft.current.scrollIntoView({ block: "start" });
  }, []);
  function inspect(n, button, claim) {
    origin.current = button;
    select({ n, claim });
    panel.current.scrollTop = 0;
  }
  function close() {
    select(null);
    requestAnimationFrame(() => origin.current?.focus());
  }

  return <>
    <div className="research-scroll" tabIndex={0} aria-label="Answer">
      <div className="reading">
        {work.report?.turns.map((turn, i) => <Turn key={i} turn={turn} selection={selection} inspect={inspect}/>)}
        {work.pending && <article className="turn pending-turn" ref={draft}>
            <h2>{question}</h2>
            {work.draft ? <Draft text={work.draft}/> : <p className="muted">{running ? "Waiting for a draft…" : "No checked answer was returned."}</p>}
          </article>}
        {!work.pending && !work.report?.turns.length && <p>No answer was saved. Review any sources found so far.</p>}
      </div>
    </div>
    <aside className="evidence" aria-label="Research details">
      <div ref={panel} hidden={!selection} className="source-scroll">
        {selection && <Passage key={selection.n} number={selection.n} open={open}
          source={work.sources.find(s => s.n === selection.n)} close={close}/>}
      </div>
      <div hidden={!!selection} className="source-scroll" tabIndex={0}>
      {running && work.stage?.detail && <p>{work.stage.detail}</p>}
      {work.questions.length > 0 && <><h3>Sub-questions</h3>
        <ol>{work.questions.map((q, i) => <li key={i}>{q}</li>)}</ol></>}
      {library}
      <h3>Sources · {work.sources.length}</h3>
      {!work.sources.length && <p className="muted">No sources yet.</p>}
      {work.sources.map(s =>
        <button className="source-item" key={s.n} onClick={e => inspect(s.n, e.currentTarget)}>
          <strong>[{s.n}] {s.title}</strong>
          <Metadata source={s}/>
        </button>)}
      </div>
    </aside>
  </>;
}
