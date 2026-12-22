import { useEffect, useState } from "react";
import { Fruit } from "./fruit.jsx";

// A terminal workspace works in a console window of its own. This page opens it.
export function Terminal({ ws }) {
  const [folder, setFolder] = useState("");
  const [message, setMessage] = useState("");
  useEffect(() => { window.pywebview.api.overview(ws).then(info => setFolder(info.folder), e => setMessage(e.message)); }, [ws]);
  async function open() {
    setMessage("");
    try { await window.pywebview.api.open_terminal(ws); setMessage("Opened in a window of its own."); }
    catch (e) { setMessage(e.message); }
  }
  return <main className="home">
    <h2><Fruit id="lemon"/> {ws}</h2>
    <p>Project folder · <code>{folder}</code></p>
    <button className="primary" onClick={open}>Open the terminal</button>
    <p role="status">{message}</p>
    <h2>What to type there</h2>
    <ul className="muted">
      <li>What you want in plain words, such as <code>Find out why the tests fail and fix it</code></li>
      <li><code>/plan</code> and a big task: it makes a plan first, then works on one phase at a time</li>
      <li><code>/paper</code> and a topic, or <code>/research</code> and a question</li>
      <li><code>/help</code> for everything else. Ctrl+C stops it.</li>
    </ul>
    <p className="muted">It shows every change to a file and asks before it saves. If you change the Sandbox switch here, open the terminal again.</p>
  </main>;
}
