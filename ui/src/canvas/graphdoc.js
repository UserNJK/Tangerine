// Graph file <-> canvas. Our own serializer: only what the graph file holds goes back
// into it (not React Flow's toObject(), which would add selection, sizes and so on).
// Pure functions, so `node --test` can check them without a browser.

export const START = "__start__";
export const END = "__end__";

// A handle id carries its direction, so an input and an output may share a name.
export const handleId = (direction, port) => `${direction}:${port}`;
export const portOf = (handle) => handle.slice(handle.indexOf(":") + 1);

const GRID = { x: 260, y: 160 };

// Lay out the flow path first, followed by unconnected boxes and slot resources.
export function autoLayout(doc) {
  // Visit each box once, even when a Loop returns to a previous box.
  const edges = doc.edges ?? [];
  const queue = [START], seen = new Set();
  const visit = id => {
    if (id === END || seen.has(id)) return;
    seen.add(id);
    for (const e of edges) if (e.kind === "flow" && e.from[0] === id) queue.push(e.to[0]);
  };
  for (const id of queue) visit(id);
  seen.add(END);
  for (const c of doc.containers ?? []) seen.add(c.id);
  const width = Math.max(3, Math.ceil(Math.sqrt(seen.size)));
  return Object.fromEntries([...seen].map((id,i) =>
    [id,[40 + (i % width)*280,40 + Math.floor(i / width)*190]]));
}

export function docToFlow(doc) {
  const saved = doc.ui?.pos ?? {};
  const guess = Object.keys(saved).length ? null : autoLayout(doc);
  const place = (id, i) => {
    const p = saved[id] ?? guess?.[id];
    return p ? { x: p[0], y: p[1] } : { x: 40 + (i % 4) * GRID.x, y: 40 + Math.floor(i / 4) * GRID.y };
  };
  const containers = doc.containers ?? [];
  const nodes = [
    { id: START, type: "end", deletable: false, position: place(START, 0), data: { label: "Start" } },
    ...containers.map((c, i) => ({
      id: c.id,
      type: "box",
      position: place(c.id, i + 1),
      data: { typeId: c.type, v: c.v, config: c.config ?? {} },
    })),
    { id: END, type: "end", deletable: false, position: place(END, containers.length + 1), data: { label: "End" } },
  ];
  const edges = (doc.edges ?? []).map((e) => ({
    id: edgeId(e.kind, e.from, e.to),
    source: e.from[0],
    sourceHandle: handleId("out", e.from[1]),
    target: e.to[0],
    targetHandle: handleId("in", e.to[1]),
    data: e.approval ? { kind: e.kind, approval: e.approval } : { kind: e.kind },
  }));
  return { nodes, edges };
}

export function edgeId(kind, from, to) {
  return `${kind}:${from[0]}.${from[1]}->${to[0]}.${to[1]}`;
}

// `base` is the graph file the canvas was opened from: settings, code and anything the
// canvas does not edit are kept from it.
export function flowToDoc(base, nodes, edges, code, viewport) {
  const boxes = nodes.filter((n) => n.type === "box");
  const pos = {};
  for (const n of nodes) pos[n.id] = [Math.round(n.position.x), Math.round(n.position.y)];
  const ui = { ...(base.ui ?? {}), pos };
  if (viewport) ui.viewport = [viewport.x, viewport.y, viewport.zoom];
  const live = new Set(boxes.map((n) => n.id));
  return {
    ...base,
    containers: boxes.map((n) => ({ id: n.id, type: n.data.typeId, v: n.data.v, config: n.data.config })),
    edges: edges.map((e) => {
      const out = { kind: e.data.kind, from: [e.source, portOf(e.sourceHandle)], to: [e.target, portOf(e.targetHandle)] };
      if (e.data.approval) out.approval = e.data.approval;
      return out;
    }),
    code: Object.fromEntries(Object.entries(code ?? base.code ?? {})),
    ui: { ...ui, collapsed: (ui.collapsed ?? []).filter((id) => live.has(id)) },
  };
}

// Mirrors registry.types_connect: same type, "any" on either side, or a listed cast.
export function typesConnect(src, dst, casts) {
  return src === dst || src === "any" || dst === "any" || casts.some(([a, b]) => a === src && b === dst);
}

// Can an edge go from this output port to this input port? Returns the edge kind or null.
export function connectionKind(outPort, inPort, casts) {
  if (!outPort || !inPort || outPort.kind !== inPort.kind) return null;
  if (outPort.kind === "data" && !typesConnect(outPort.dtype, inPort.dtype, casts)) return null;
  if (outPort.kind === "slot" && outPort.name !== inPort.name) return null;
  return outPort.kind;
}

// A new container id from its type: "python", "python_2", ...
export function newId(typeId, taken) {
  const stem = typeId.split(".").pop().replace(/[^a-z0-9_]/g, "_");
  if (!taken.has(stem)) return stem;
  for (let i = 2; ; i++) if (!taken.has(`${stem}_${i}`)) return `${stem}_${i}`;
}
