// Used by tests/test_canvas_roundtrip.py. Reads a graph file on stdin.
//   node roundtrip.mjs save  -> opens it on the "canvas", moves one box, saves it, prints the file
//   node roundtrip.mjs view  -> prints what the canvas would show (boxes, places, settings, wires)
import { docToFlow, flowToDoc } from "../src/canvas/graphdoc.js";

const doc = JSON.parse(await new Promise((done) => {
  let text = "";
  process.stdin.on("data", (c) => (text += c)).on("end", () => done(text));
}));
const { nodes, edges } = docToFlow(doc);

if (process.argv[2] === "save") {
  const moved = nodes.map((n, i) => (i === 1 ? { ...n, position: { x: n.position.x + 40.4, y: n.position.y + 7.6 } } : n));
  process.stdout.write(JSON.stringify(flowToDoc(doc, moved, edges, doc.code, { x: 12, y: -8, zoom: 0.9 })));
} else {
  const view = {
    nodes: nodes.map(({ id, type, position, data }) => ({ id, type, position, data })).sort((a, b) => a.id.localeCompare(b.id)),
    edges: edges.map(({ id, source, sourceHandle, target, targetHandle, data }) => ({ id, source, sourceHandle, target, targetHandle, data })).sort((a, b) => a.id.localeCompare(b.id)),
    code: doc.code ?? {},
  };
  process.stdout.write(JSON.stringify(view));
}
