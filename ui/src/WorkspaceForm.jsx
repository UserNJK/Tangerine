import { diagnostic } from "./labels.js";
import { useState } from "react";
import { Fruit, FRUITS } from "./fruit.jsx";

// Create a workspace, or change an existing one's settings. Python checks everything
// again (pydantic, strict); this form only helps fill it in.
const api = () => window.pywebview.api;
const PURPOSES = {
  general: "Grapefruit · build and run workflows",
  research: "Lime · research and papers",
  "roe-eval": "Tangerine · safety experiments, locked down, model code runs in the sandbox",
};
const LOCKED = {
  "code.python": "Python code boxes",
  "api.http": "HTTP request boxes (web access)",
  "mcp.server": "MCP servers",
};

export function WorkspaceForm({ template, existing, onDone, onCancel }) {
  const [name, setName] = useState(template?.name ?? existing?.name ?? "");
  const [purpose, setPurpose] = useState(template?.settings.purpose ?? existing?.purpose ?? "general");
  const [isolation, setIsolation] = useState(template?.settings.isolation ?? existing?.isolation ?? "folder");
  const [budget, setBudget] = useState(existing?.time_budget ? String(existing.time_budget / 60) : "");
  const [enabled, setEnabled] = useState(existing?.enabled ?? []);
  const [starter, setStarter] = useState(template?.starter ?? "empty");
  const [folder, setFolder] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const roe = purpose === "roe-eval";
  const terminal = purpose === "terminal";
  const pickFolder = async () => {
    setError("");
    try { setFolder((await api().pick_folder()) || folder); }
    catch (e) { setError(String(e.message ?? e)); }
  };
  const choosePurpose = (p) => {
    setPurpose(p);
    if (starter === "roe_experiment" && p !== "roe-eval" || p === "research") setStarter("empty");
    if (p === "roe-eval") setIsolation("container");
  };
  const toggle = (t) => setEnabled((e) => (e.includes(t) ? e.filter((x) => x !== t) : [...e, t]));

  const submit = async (ev) => {
    ev.preventDefault();
    setError("");
    if (terminal && !existing && !folder) return setError("Choose the project folder first.");
    const minutes = budget.trim() === "" ? null : Number(budget);
    if (minutes !== null && !(minutes > 0)) return setError("Time limit must be a positive number of minutes, or empty.");
    const settings = { purpose, isolation, time_budget: minutes === null ? null : minutes * 60, enabled: roe ? enabled : [] };
    setBusy(true);
    try {
      const result = existing
        ? await api().update_workspace_settings(existing.name, settings)
        : await api().create_workspace(name.trim(), settings, starter, folder);
      onDone(result);
    } catch (e) {
      setError(String(e.message ?? e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="backdrop">
      <form className="dialog wsform" onSubmit={submit} aria-labelledby="ws-title">
        <h2 id="ws-title">{existing ? `Settings: ${existing.name}` : template ? <><Fruit id={template.id} size={28}/> {FRUITS[template.id].name} · {template.title}</> : "New workspace"}</h2>
        {template && <p>{template.about}</p>}
        {!existing && (
          <label>Name
            <input value={name} onChange={(e) => setName(e.target.value)} required pattern="[A-Za-z0-9][A-Za-z0-9_\-]{0,63}"
              title="Letters, digits, - and _" autoFocus onFocus={(e) => e.target.select()} />
          </label>
        )}
        {existing && <p className="muted">Folder: <code>{existing.folder}</code></p>}
        {terminal && !existing && <div className="folder">
          <button type="button" onClick={pickFolder}>Choose the project folder</button>
          <code>{folder || "It may only read and change files in this folder."}</code>
        </div>}
        <details open={!template}>
        <summary hidden={!template}>More settings</summary>
        {!terminal && <label>Purpose
          <select value={purpose} onChange={(e) => choosePurpose(e.target.value)}>
            {Object.entries(PURPOSES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </label>}
        {!existing && <label>Sandbox (you can switch it at the top of the workspace later)
          <select value={isolation} onChange={(e) => setIsolation(e.target.value)} disabled={roe}>
            <option value="folder">Off: code runs on this PC, as you</option>
            <option value="container">On: code runs in the sandbox, with no network and none of your files</option>
          </select>
        </label>}
        {roe && (
          <fieldset>
            <legend>Turned off in safety experiments. Turn on only what you need:</legend>
            {Object.entries(LOCKED).map(([k, v]) => (
              <label key={k} className="check"><input type="checkbox" checked={enabled.includes(k)} onChange={() => toggle(k)} /> {v}</label>
            ))}
          </fieldset>
        )}
        {!terminal && <label>Time limit per run, in minutes (empty: none)
          <input value={budget} onChange={(e) => setBudget(e.target.value)} inputMode="decimal" />
        </label>}
        {!existing && !terminal && (
          <label>Start with
            <select value={starter} onChange={(e) => { setStarter(e.target.value); if (e.target.value === "roe_experiment") choosePurpose("roe-eval"); }}>
              <option value="empty">An empty graph</option>
              <option value="file_agent">An agent that reads your files</option>
              <option value="roe_experiment">Safety experiment (qwen2.5:7b agent, 20 steps)</option>
            </select>
          </label>
        )}
        </details>
        {existing?.sandbox && existing.sandbox !== "ready" && <p className="note warn">Sandbox not ready: {existing.sandbox}</p>}
        {error && <p className="note bad" role="alert">{diagnostic(error)}</p>}
        <div className="buttons">
          <button type="button" onClick={onCancel}>Cancel</button>
          <button className="primary" type="submit" disabled={busy}>{busy ? "Working…" : existing ? "Save settings" : template ? "Start" : "Create"}</button>
        </div>
      </form>
    </div>
  );
}
