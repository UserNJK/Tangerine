import { diagnostic } from "../labels.js";
import { useEffect, useState } from "react";

// Settings for the selected box, drawn from its JSON Schema (pydantic, in Python).
// Python, Router and Loop also get their code here.

const LONG_TEXT = new Set(["system_prompt", "template", "prompt", "formula"]);

function resolve(schema, root) {
  if (schema?.$ref) return root.$defs?.[schema.$ref.split("/").pop()] ?? {};
  const options = schema?.anyOf?.filter((s) => s.type !== "null");
  return options?.length === 1 ? resolve(options[0], root) : schema ?? {};
}

function JsonField({ id, value, onChange }) {
  const [text, setText] = useState(JSON.stringify(value ?? null, null, 2));
  const [bad, setBad] = useState("");
  useEffect(() => setText(JSON.stringify(value ?? null, null, 2)), [value]);
  return (
    <>
      <textarea id={id} rows={4} className="mono" value={text} onChange={(e) => setText(e.target.value)}
        onBlur={() => { try { onChange(JSON.parse(text)); setBad(""); } catch { setBad("Check the brackets and quotes, then try again."); } }} />
      {bad && <span className="bad">{bad}</span>}
    </>
  );
}

function Field({ name, schema, root, value, onChange, credentialNames }) {
  const s = resolve(schema, root);
  const id = `f-${name}`;
  let input;
  if (s.enum) {
    input = <select id={id} value={value ?? ""} onChange={(e) => onChange(e.target.value)}>{s.enum.map((o) => <option key={o}>{o}</option>)}</select>;
  } else if (s.type === "boolean") {
    input = <input id={id} type="checkbox" checked={!!value} onChange={(e) => onChange(e.target.checked)} />;
  } else if (s.type === "integer" || s.type === "number") {
    input = <input id={id} type="number" step={s.type === "integer" ? 1 : "any"} value={value ?? ""}
      onChange={(e) => e.target.value !== "" && onChange(s.type === "integer" ? parseInt(e.target.value, 10) : parseFloat(e.target.value))} />;
  } else if (s.type === "string" && name === "credential") {
    input = (
      <>
        <input id={id} list="credential-names" value={value ?? ""} placeholder="a name, never the secret" onChange={(e) => onChange(e.target.value)} />
        <datalist id="credential-names">{credentialNames.map((n) => <option key={n} value={n} />)}</datalist>
      </>
    );
  } else if (s.type === "string") {
    input = LONG_TEXT.has(name)
      ? <textarea id={id} rows={5} value={value ?? ""} onChange={(e) => onChange(e.target.value)} />
      : <input id={id} value={value ?? ""} onChange={(e) => onChange(e.target.value)} />;
  } else if (s.type === "array" && resolve(s.items, root).type === "string") {
    input = <input id={id} value={(value ?? []).join(", ")} placeholder="comma separated"
      onChange={(e) => onChange(e.target.value.split(",").map((x) => x.trim()).filter(Boolean))} />;
  } else {
    input = <JsonField id={id} value={value} onChange={onChange} />;
  }
  return (
    <div className="field">
      <label htmlFor={id}>{s.title ?? schema.title ?? name}</label>
      {input}
      {s.description && <span className="muted small">{s.description}</span>}
    </div>
  );
}

export function SidePanel({ last, node, type, code, credentialNames, onConfig, onCode, onDelete }) {
  if (!node) return <aside className="panel muted"><h2>Build a graph</h2><p>Choose Add box, then click a name or drag it onto the canvas.</p>
    <p>Drag from a connector to empty space to see compatible boxes. Select a box to edit its settings.</p>
    <p>Ctrl+S saves. Ctrl+Z undoes the last edit. Ctrl+Y restores it.</p></aside>;
  const schema = type.config;
  const config = node.data.config;
  const set = (k, v) => onConfig({ ...config, [k]: v });
  return (
    <aside className="panel" aria-label={`Settings for ${node.id}`}>
      <h2>{node.id} <span className="muted">{type.dsl_name}</span></h2>
      {last && <section><strong>Last run · {last.state} {last.end && (last.end-last.start).toFixed(2)+"s"}</strong>
        {last.error && <p className="bad">{diagnostic(last.error)}</p>}
        <details><summary>Show raw input and output</summary>
          Input<pre>{JSON.stringify(last.input,null,2)}</pre>Output<pre>{JSON.stringify(last.output,null,2)}</pre>
        </details></section>}
      <p className="muted small">{type.doc}</p>
      {node.data.portError && <p className="bad">{diagnostic(node.data.portError)}</p>}
      {Object.entries(schema.properties ?? {}).map(([k, s]) =>
        type.code_fields.includes(k) ? null : (
          <Field key={k} name={k} schema={s} root={schema} value={config[k] ?? s.default} credentialNames={credentialNames} onChange={(v) => set(k, v)} />
        ))}
      {type.code_fields.map((f) => {
        const fn = config[f] || "";
        return (
          <div className="field" key={f}>
            <label htmlFor={`code-${f}`}>{f === "until" ? "Stop when this returns True" : "Code"} <span className="muted">(function {fn || "—"})</span></label>
            {fn ? (
              <textarea id={`code-${f}`} className="mono code" rows={14} spellCheck={false} value={code[fn] ?? ""} onChange={(e) => onCode(fn, e.target.value)} />
            ) : (
              <button onClick={() => set(f, node.id)}>Add code</button>
            )}
            <span className="muted small">The risk gate checks this code before every run.</span>
          </div>
        );
      })}
      <button className="danger" onClick={onDelete}>Delete box</button>
    </aside>
  );
}
