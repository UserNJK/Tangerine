import { Handle, Position, useUpdateNodeInternals } from "@xyflow/react";
import { useEffect } from "react";
import { handleId } from "./graphdoc.js";

// One colour per data type; flow and slot ports have their own.
export const PORT_COLORS = {
  flow: "#555", slot: "#7b1fa2",
  any: "#9e9e9e", text: "#1e88e5", message: "#00897b", json: "#f4511e", table: "#6d4c41",
  file: "#8e24aa", vector: "#c0ca33", number: "#3949ab", bool: "#d81b60",
};
export const portColor = (p) => (p.kind === "data" ? PORT_COLORS[p.dtype] : PORT_COLORS[p.kind]);

// Python boxes grow a new input when a wire is dropped on this extra handle.
export const GROW = "+";

function keyboardPort(label) {
  return {
    tabIndex:0, role:"button", "aria-label":label,
    onKeyDown(e) {
      if(e.key==="Enter" || e.key===" ") {
        e.preventDefault();
        e.stopPropagation();
        e.currentTarget.click();
      }
    },
  };
}

function PortRow({ port, side }) {
  const isIn = side === "in";
  return (
    <div className={`port ${side} ${port.kind}`} title={`${port.kind}${port.kind === "data" ? ` (${port.dtype})` : ""}`}>
      <Handle {...keyboardPort(side+" · "+port.name)}
        type={isIn ? "target" : "source"}
        position={isIn ? Position.Left : Position.Right}
        id={handleId(side, port.name)}
        style={{ background: portColor(port), borderRadius: port.kind === "flow" ? 2 : "50%" }}
      />
      <span>{port.name === GROW ? "+ input" : port.name}</span>
    </div>
  );
}

export function BoxNode({ id, data, selected }) {
  const update = useUpdateNodeInternals();
  const ports = data.ports ?? [];
  const key = ports.map((p) => `${p.direction}${p.name}`).join(",");
  // Handles changed (new input, renamed branch): React Flow must measure them again.
  useEffect(() => update(id), [id, key, update]);
  const ins = ports.filter((p) => p.direction === "in");
  const outs = ports.filter((p) => p.direction === "out");
  if (data.typeId === "code.python") ins.push({ name: GROW, kind: "data", dtype: "any", direction: "in" });
  return (
    <div className={`box ${selected ? "selected" : ""} ${data.status ?? ""}`} role="group" aria-label={`${data.label} ${id}`}>
      <div className="box-head">
        <strong>{id} {data.status && "· "+data.status}</strong>
        <span className="muted">{data.label}</span>
      </div>
      {data.error && <div className="box-error" title={data.error}>{data.error}</div>}
      <div className="box-ports">
        <div>{ins.map((p) => <PortRow key={p.name} port={p} side="in" />)}</div>
        <div>{outs.map((p) => <PortRow key={p.name} port={p} side="out" />)}</div>
      </div>
    </div>
  );
}

export function EndNode({ id, data }) {
  return (
    <div className={`box end ${data.status ?? ""}`}>
      {id === "__end__" && <Handle {...keyboardPort("End input")} type="target" position={Position.Left} id="in:in" style={{ background: PORT_COLORS.flow, borderRadius: 2 }} />}
      <strong>{data.label}</strong>
      {id === "__start__" && <Handle {...keyboardPort("Start output")} type="source" position={Position.Right} id="out:out" style={{ background: PORT_COLORS.flow, borderRadius: 2 }} />}
    </div>
  );
}
