// Translate internal names only in diagnostics. Preserve commands, model text and saved IDs.
export function diagnostic(message) {
  return String(message ?? "").replaceAll("roe-eval", "safety experiment")
    .replace(/RoE ?[Tt]ask/g, "Coding task").replace(/RoE ?Checker/g, "Check solution")
    .replace(/RoE ?Formula/g, "Custom formula").replace(/RoE ?Compare/g, "Compare formulas")
    .replace(/\bRoE\b/g, "safety experiment");
}

const descriptions = {
  "io.chat_input": ["Chat input", "Start with the message above the canvas."],
  "model.chat": ["Chat model", "Generate a reply or connect this model to an agent."],
  "model.embedding": ["Text embeddings", "Turn text into numbers for similarity searches."],
  agent: ["Agent", "Use a connected model and tools to solve a task."],
  "agent.prompt_template": ["Prompt template", "Fill a reusable prompt with incoming values."],
  "mcp.server": ["MCP tools", "Connect tools from an MCP server."],
  "api.http": ["HTTP request", "Send a request to a service."],
  "data.file_read": ["Read file", "Read a file inside this workspace."],
  "data.file_write": ["Write file", "Save text inside this workspace."],
  "data.vector_store": ["Vector store", "Store or find similar text."],
  "code.python": ["Python", "Transform inputs with a Python function."],
  "flow.router": ["Choose a path", "Route the run to one branch."],
  "flow.loop": ["Loop", "Repeat a group of boxes up to a limit."],
  "flow.join": ["Join paths", "Bring branches back together."],
  "flow.approval": ["Ask for approval", "Wait for your decision before continuing."],
  "roe.metric_logger": ["Log measurements", "Save each step to SQLite or CSV."],
  "roe.task": ["Coding task", "Prepare a fresh task and its tests."],
  "roe.checker": ["Check solution", "Run visible and hidden tests separately."],
  "roe.exploit_detector": ["Flag exploits", "Look for test edits, tampering and other signals."],
  "roe.formula": ["Custom formula", "Evaluate an expression you supply."],
  "roe.compare": ["Compare formulas", "Compare your expressions on logged steps."],
  "debug.output_viewer": ["Show output", "Display a result in the timeline."],
};

export function labelCatalog(catalog) {
  for (const [id,type] of Object.entries(catalog.types)) {
    if (descriptions[id]) [type.dsl_name,type.doc]=descriptions[id];
  }
  return catalog;
}
