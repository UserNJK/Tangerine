import { Background, Controls, MiniMap, ReactFlow, useNodesInitialized, useReactFlow } from "@xyflow/react";
import { memo, useRef, useLayoutEffect, useCallback, useEffect, useMemo, useState } from "react";
import { BoxNode, EndNode, GROW, portColor, PORT_COLORS } from "./BoxNode.jsx";
import { autoLayout, connectionKind, docToFlow, edgeId, flowToDoc, handleId, newId, portOf } from "./graphdoc.js";
import { SidePanel } from "./SidePanel.jsx";

const api = () => window.pywebview.api;
const nodeTypes = { box: memo(BoxNode), end: EndNode };
const END_PORTS = { __start__: [{ name: "out", kind: "flow", direction: "out" }], __end__: [{ name: "in", kind: "flow", direction: "in" }] };

function stub(typeId, fn, config) {
  if (typeId === "flow.loop") return `def ${fn}(value):\n    return True  # stop after one pass\n`;
  if (typeId === "flow.router") return `def ${fn}(value):\n    return "default"  # a branch id\n`;
  const args = config.inputs?.length ? config.inputs : ["value"];
  return `def ${fn}(${args.join(", ")}):\n    return ${args[0]}\n`;
}

// Filtered list of container types; opens where a wire was dropped, or from "Add box".
function Picker({ at, choices, onPick, onClose }) {
  const [q, setQ] = useState("");
  const shown = choices.filter((c) => `${c.name} ${c.typeId}`.toLowerCase().includes(q.toLowerCase()));
  const grouped = Object.groupBy(shown,c=>c.group);
  return (
    <div className="picker" style={{ left: Math.min(at.x,innerWidth-300), top: Math.min(at.y,innerHeight-380) }} role="dialog" aria-label="Add a box">
      <input autoFocus value={q} placeholder="Find a box, then click or drag it" aria-label="Filter box types" onChange={(e) => setQ(e.target.value)}
        onKeyDown={(e) => { if (e.key === "Escape") onClose(); if (e.key === "Enter" && shown[0]) onPick(shown[0]); }} />
      <ul>
        {Object.entries(grouped).map(([group,items])=><li key={group}><strong>{group}</strong>
          {items.map(c=><button key={c.typeId} draggable onDragStart={e=>e.dataTransfer.setData("application/x-citrusdesk",c.typeId)}
            onClick={()=>onPick(c)}>{c.name}<small className="muted">{c.doc}</small></button>)}</li>)}
        {shown.length === 0 && <li className="muted small">No matching boxes. Try another search.</li>}
      </ul>
      <button className="link" onClick={onClose}>Cancel</button>
    </div>
  );
}

export function Canvas({ ws, theme, catalog, onDirty, monitor, status, busy, onRun, onMessage }) {
  const flow = useReactFlow();
  const [base, setBase] = useState(null);
  const [nodes, setNodes] = useState([]);
  const [edges, setEdges] = useState([]);
  const [code, setCode] = useState({});
  const [defaults, setDefaults] = useState({}); // typeId -> ports with the default config
  const [picker, setPicker] = useState(null); // {screen, flowPos, from}
  const [text, setText] = useState("");

  const typeName = (typeId) => catalog.types[typeId]?.dsl_name ?? typeId;
  const portsOf = useCallback((id) => END_PORTS[id] ?? nodes.find((n) => n.id === id)?.data.ports ?? [], [nodes]);

  const portCache=useRef(new Map());
  const fetchPorts = useCallback(async (id, typeId, config) => {
    try {
      const key=JSON.stringify([typeId,config]);
      const cache=portCache.current;
      if(cache.size>256) cache.clear();
      if(!cache.has(key)) cache.set(key,api().ports(typeId,config));
      const ports=await cache.get(key);
      setNodes((ns) => ns.map((n) => (n.id === id && n.data.config === config ? { ...n, data: { ...n.data, ports, portError: null } } : n)));
      return ports;
    } catch (e) {
      setNodes((ns) => ns.map((n) => (n.id === id && n.data.config === config ? { ...n, data: { ...n.data, portError: String(e.message ?? e) } } : n)));
      return null;
    }
  }, []);

  useEffect(() => {
    (async () => {
      const entries = await Promise.all(Object.keys(catalog.types).map(async (t) => [t, await api().ports(t, {})]));
      setDefaults(Object.fromEntries(entries));
    })();
  }, [catalog]);

  useEffect(() => {
    (async () => {
      let doc;
      try { doc=await api().get_graph(ws); }
      catch(e) { onMessage({ok:false,issues:["Could not open this graph. Check its workspace file. "+e.message]}); return; }
      const { nodes: ns, edges: es } = docToFlow(doc);
      setBase(doc);
      setCode(doc.code ?? {});
      setNodes(ns.map((n) => (n.type === "box" ? { ...n, data: { ...n.data, label: typeName(n.data.typeId) } } : n)));
      setEdges(es);

      for (const n of ns) if (n.type === "box") fetchPorts(n.id, n.data.typeId, n.data.config);
    })();
  }, [ws]); // eslint-disable-line react-hooks/exhaustive-deps

  const onNodesChange = useCallback((changes) => { setNodes((ns) => changes.applyTo(ns)); }, []);
  const onEdgesChange = useCallback((changes) => { setEdges((es) => changes.applyTo(es)); }, []);

  const kindFor = (c) => {
    const out = portsOf(c.source).find((p) => p.direction === "out" && p.name === portOf(c.sourceHandle));
    if (portOf(c.targetHandle) === GROW) return out?.kind === "data" ? "data" : null;
    const inn = portsOf(c.target).find((p) => p.direction === "in" && p.name === portOf(c.targetHandle));
    if (!out || !inn || c.source === c.target) return null;
    const kind = connectionKind(out, inn, catalog.casts);
    // a one-edge input (Agent model, memory) that already has its edge
    if (kind && inn.many === false && edges.some((e) => e.target === c.target && e.targetHandle === c.targetHandle)) return null;
    return kind;
  };
  const isValidConnection = (c) => kindFor(c) !== null;

  const addEdge = (c, kind) => {
    const id = edgeId(kind, [c.source, portOf(c.sourceHandle)], [c.target, portOf(c.targetHandle)]);
    setEdges((es) => (es.some((e) => e.id === id) ? es : [...es, { ...c, id, data: { kind } }]));
  };

  const onConnect = async (c) => {
    const kind = kindFor(c);
    if (!kind) return;
    if (portOf(c.targetHandle) === GROW) {
      // autogrow: a new Python input named after the output it comes from
      const target = nodes.find((n) => n.id === c.target);
      const taken = new Set(target.data.config.inputs ?? ["value"]);
      let name = portOf(c.sourceHandle).replace(/[^a-z0-9_]/gi, "_").toLowerCase() || "value";
      for (let i = 2; taken.has(name); i++) name = `${portOf(c.sourceHandle)}_${i}`;
      const config = { ...target.data.config, inputs: [...taken, name] };
      setNodes((ns) => ns.map((n) => (n.id === c.target ? { ...n, data: { ...n.data, config } } : n)));
      fetchPorts(c.target, target.data.typeId, config);
      addEdge({ ...c, targetHandle: handleId("in", name) }, "data");
      return;
    }
    addEdge(c, kind);
  };

  const choicesFor = (from) =>
    Object.entries(catalog.types)
      .map(([typeId, t]) => ({ typeId, name: t.dsl_name, doc:t.doc, group: ({flow:"Run order",roe:"Experiments",model:"Models",agent:"Models",io:"Input and output",debug:"Input and output"})[typeId.split(".")[0]] ?? "Tools and files", ports: defaults[typeId] ?? [] }))
      .filter((c) => {
        if (!from) return true;
        const want = from.direction === "out" ? "in" : "out";
        return c.ports.some((p) => p.direction === want &&
          (from.direction === "out" ? connectionKind(from, p, catalog.casts) : connectionKind(p, from, catalog.casts)));
      });

  const onConnectEnd = (event, state) => {
    if (state.isValid || state.toNode || !state.fromHandle) return;
    const point = "changedTouches" in event ? event.changedTouches[0] : event;
    const fromPort = portsOf(state.fromNode.id).find((p) => handleId(p.direction, p.name) === state.fromHandle.id);
    if (!fromPort) return;
    setPicker({ screen: { x: point.clientX, y: point.clientY }, flowPos: flow.screenToFlowPosition({ x: point.clientX, y: point.clientY }), from: { ...fromPort, node: state.fromNode.id } });
  };

  const pick = async (choice, drop=picker) => {
    const { flowPos, from } = drop;
    setPicker(null);
    const id = newId(choice.typeId, new Set(nodes.map((n) => n.id)));
    const t = catalog.types[choice.typeId];
    const config = {};
    const ports=choice.ports;
    if (t.code_fields.includes("code")) {
      config.code = id;
      setCode((cs) => ({ ...cs, [id]: stub(choice.typeId, id, config) }));
    }
    setNodes((ns) => [...ns, { id, type: "box", position: flowPos, data: { typeId: choice.typeId, v: t.version, config, ports, label: t.dsl_name } }]);
    fetchPorts(id, choice.typeId, config);
    if (!from || !ports) return;
    const want = from.direction === "out" ? "in" : "out";
    const match = ports.find((p) => p.direction === want &&
      (want === "in" ? connectionKind(from, p, catalog.casts) : connectionKind(p, from, catalog.casts)));
    if (!match) return;
    const c = want === "in"
      ? { source: from.node, sourceHandle: handleId("out", from.name), target: id, targetHandle: handleId("in", match.name) }
      : { source: id, sourceHandle: handleId("out", match.name), target: from.node, targetHandle: handleId("in", from.name) };
    addEdge(c, from.kind);
  };

  const selected = nodes.find((n) => n.selected && n.type === "box");

  const setConfig = (config) => {
    const id = selected.id;
    setNodes((ns) => ns.map((n) => (n.id === id ? { ...n, data: { ...n.data, config } } : n)));
    for (const f of catalog.types[selected.data.typeId].code_fields) {
      const fn = config[f];
      if (fn && code[fn] === undefined) setCode((cs) => ({ ...cs, [fn]: stub(selected.data.typeId, fn, config) }));
    }
    fetchPorts(id, selected.data.typeId, config);
  };

  const removeSelected = () => {
    const id = selected.id;
    setNodes((ns) => ns.filter((n) => n.id !== id));
    setEdges((es) => es.filter((e) => e.source !== id && e.target !== id));
  };

  const currentDoc = () => {
    const used = new Set(nodes.filter((n) => n.type === "box").flatMap((n) =>
      catalog.types[n.data.typeId].code_fields.map((f) => n.data.config[f]).filter(Boolean)));
    const kept = Object.fromEntries(Object.entries(code).filter(([k]) => used.has(k)));
    return flowToDoc(base, nodes, edges, kept, flow.getViewport());
  };

  const save = async () => {
    const signature=stack.current.now?.key;
    let result;
    try { result=await api().save_graph(ws,currentDoc()); }
    catch(e) { result={ok:false,issues:["Check that the workspace folder is writable. "+e.message]}; }
    if (result.ok) {
      stack.current.saved=signature;
      onDirty(stack.current.now?.key!==signature);
    }
    onMessage(result);
    return result;
  };

  const run = async () => {
    const result = await save();
    if (result.ok && result.not_ready.length === 0) onRun(text);
  };

  const credentialNames = useMemo(() => [...new Set(nodes.map((n) => n.data.config?.credential).filter(Boolean))], [nodes]);

  // Live run status and edge colours are drawn from state, not stored in the graph.
  const shownNodes = useMemo(() => nodes.map((n) => (status[n.id] ? { ...n, data: { ...n.data, status: status[n.id].state, error: status[n.id].error } } : n)), [nodes, status]);
  const shownEdges = useMemo(() => edges.map((e) => {
    const out = portsOf(e.source).find((p) => p.direction === "out" && p.name === portOf(e.sourceHandle));
    const color = out ? portColor(out) : PORT_COLORS.any;
    return { ...e, animated: status[e.target]?.state === "running", style: { stroke: color, strokeWidth: e.data.kind === "flow" ? 2.5 : 1.5, strokeDasharray: e.data.kind === "slot" ? "6 4" : undefined } };
  }), [edges, status, portsOf]);

  const stack=useRef({past:[],future:[]});
  const [,redraw]=useState(0);
  useLayoutEffect(()=>{
    if (!base || nodes.some(n=>n.dragging)) return;
    const h=stack.current;
    const key=JSON.stringify([nodes.map(n=>[n.id,n.position,n.data.typeId,n.data.config]),edges.map(e=>[e.id,e.data]),code]);
    if (h.now?.key===key) return;
    if (!h.now) h.saved=key;
    else {
      h.past=[...h.past.slice(-79),h.now];
      h.future=[];
    }
    h.now={nodes,edges,code,key};
    onDirty(key!==h.saved);
    redraw(v=>v+1);
  },[base,nodes,edges,code,onDirty]);

  function travel(back) {
    const h=stack.current;
    const target=(back?h.past:h.future).pop();
    if (!target) return;
    (back?h.future:h.past).push(h.now);
    h.now=target;
    setNodes(target.nodes);
    setEdges(target.edges);
    setCode(target.code);
    onDirty(target.key!==h.saved);
    onMessage(null);
    for (const n of target.nodes) if(n.type==="box") fetchPorts(n.id,n.data.typeId,n.data.config);
  }
  function tidy() {
    const pos=autoLayout(currentDoc());
    setNodes(ns=>ns.map(n=>({...n,position:{x:pos[n.id][0],y:pos[n.id][1]}})));
    setTimeout(()=>flow.fitView({padding:24}),100);
  }
  const container=useRef(null);
  const measured=useNodesInitialized();
  const opened=useRef(false);
  useEffect(()=>{
    if(!base || !measured || opened.current || nodes.some(n=>n.type==="box" && !n.data.ports && !n.data.portError)) return;
    opened.current=true;
    const [x,y,zoom]=base.ui?.viewport ?? [];
    if(zoom && Object.keys(base.ui.pos ?? {}).length) flow.setViewport({x,y,zoom});
    else flow.fitView({padding:24});
  },[base,measured,nodes,flow]);
  const showingRun=!!monitor;
  useEffect(()=>{
    if (showingRun && measured) {
      setNodes(ns=>ns.map(n=>n.selected?{...n,selected:false}:n));
      if(!container.current) return;
      const observer=new ResizeObserver(()=>flow.fitView({padding:24}));
      observer.observe(container.current);
      return ()=>observer.disconnect();
    }
  },[showingRun,flow,base,measured]);
  useEffect(()=>{
    function shortcut(e) {
      if(!container.current?.getClientRects().length || !base || !e.ctrlKey || document.querySelector(".backdrop")) return;
      const k=e.key.toLowerCase();
      if(k==="s") { e.preventDefault(); save(); }
      if(e.target.matches("input,textarea,select")) return;
      if(k==="z" || k==="y") { e.preventDefault(); travel(k==="z" && !e.shiftKey); }
    }
    window.addEventListener("keydown",shortcut);
    return ()=>window.removeEventListener("keydown",shortcut);
  });

  const needsText=nodes.some(n=>n.data.typeId==="io.chat_input");
  if (!base) return <p className="muted">Loading the graph…</p>;
  return (
    <div className="editor">
      <div className="toolbar">
        <button onClick={() => setPicker({ screen: { x: 240, y: 140 }, flowPos: flow.screenToFlowPosition({ x: 480, y: 300 }), from: null })}>Add box</button>
        <button title="Ctrl+Z" disabled={!stack.current.past.length} onClick={()=>travel(true)}>Undo</button>
        <button title="Ctrl+Y" disabled={!stack.current.future.length} onClick={()=>travel(false)}>Redo</button>
        <button onClick={tidy}>Tidy</button>
        <button title="Ctrl+S" onClick={save}>Save</button>
        <input value={text} onChange={(e) => setText(e.target.value)} placeholder={needsText?"Enter a message for Chat Input":"Message optional"} aria-label="Message" />
        <button className="primary" disabled={(needsText && !text.trim()) || busy} onClick={run}>Save and run</button>
      </div>
      <div className="editor-body">
        <div className="flow" ref={container} onDragOver={e=>e.preventDefault()} onDrop={e=>{
          e.preventDefault();
          const choice=choicesFor(picker?.from).find(c=>c.typeId===e.dataTransfer.getData("application/x-citrusdesk"));
          if(choice && picker) pick(choice,{...picker,flowPos:flow.screenToFlowPosition({x:e.clientX,y:e.clientY})});
        }}>
          <ReactFlow
            nodes={shownNodes}
            edges={shownEdges}
            forceColorMode={theme==="system"?undefined:theme}
            nodeTypes={nodeTypes} minZoom={0.08}
            onNodesChange={onNodesChange}
            onEdgesChange={onEdgesChange}
            onConnect={onConnect}
            onConnectEnd={onConnectEnd}
            isValidConnection={isValidConnection}
            deleteKeyCode={["Delete", "Backspace"]}
          >
            <Background />
            <Controls />
            {nodes.length>25 && nodes.length<150 && <MiniMap pannable zoomable />}
          </ReactFlow>
          {picker && <Picker at={picker.screen} choices={choicesFor(picker.from)} onPick={pick} onClose={() => setPicker(null)} />}
        </div>
        {monitor && !selected ? monitor : <SidePanel
          last={status[selected?.id]}
          node={selected}
          type={selected ? catalog.types[selected.data.typeId] : null}
          code={code}
          credentialNames={credentialNames}
          onConfig={setConfig}
          onCode={(fn, src) => { setCode((cs) => ({ ...cs, [fn]: src })); }}
          onDelete={removeSelected}
        />}
      </div>
    </div>
  );
}
