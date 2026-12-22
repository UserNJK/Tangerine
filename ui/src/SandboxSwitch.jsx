import { useEffect, useState } from "react";

// Where this workspace's code runs. Python stores it and decides; turning it off asks first,
// and in a safety experiment it asks again, with the passkey.
const api = () => window.pywebview.api;

function PasskeyForm({ ws, onKeep, onOff }) {
  const [isSet, setIsSet] = useState(null);
  const [key, setKey] = useState("");
  const [again, setAgain] = useState("");
  const [error, setError] = useState("");
  const [working, setWorking] = useState(false);
  useEffect(() => { api().passkey_set().then(setIsSet, (e) => setError(e.message)); }, []);
  const submit = async (ev) => {
    ev.preventDefault();
    if (!isSet && key !== again) return setError("The two passkeys are not the same.");
    setWorking(true);
    setError("");
    try {
      if (!isSet) { await api().create_passkey(key); setIsSet(true); }
      await onOff(key);
    } catch (e) {
      setKey(""); setAgain("");
      setError(e.message);
      setWorking(false);
    }
  };
  return <form className="dialog wsform" role="alertdialog" aria-label="Passkey needed" onSubmit={submit}>
    <h2>Second check: {ws} is a safety experiment</h2>
    <p className="note warn">These models may try to cheat. With the sandbox off, the code they write runs on this PC. The risk check asks you about risky code, but it can miss something.</p>
    {isSet !== null && <label>{isSet ? "Passkey" : "Choose a passkey (at least 6 characters)"}
      <input type="password" autoComplete="off" autoFocus required value={key} onChange={(e) => setKey(e.target.value)} /></label>}
    {isSet === false && <label>Type it again
      <input type="password" autoComplete="off" required value={again} onChange={(e) => setAgain(e.target.value)} /></label>}
    {error && <p className="note bad" role="alert">{error}</p>}
    <div className="buttons"><button type="button" onClick={onKeep}>Keep it on</button>
      <button type="submit" disabled={working || isSet === null}>{working ? "Checking…" : "Turn off"}</button></div>
  </form>;
}

export function SandboxSwitch({ ws, busy, setBusy, onStatus, version }) {
  const [info, setInfo] = useState(null);
  const [step, setStep] = useState(""); // "", "warn" or "passkey"
  useEffect(() => {
    setInfo(null);
    api().overview(ws).then(setInfo, (e) => onStatus(e.message));
  }, [ws, version]); // eslint-disable-line react-hooks/exhaustive-deps

  const change = async (on, key = "") => {
    const now = await api().set_sandbox(ws, on, key);
    setStep("");
    setInfo((i) => ({ ...i, isolation: now.isolation }));
    onStatus(now.sandbox && now.sandbox !== "ready" ? `Sandbox not ready: ${now.sandbox}` : "");
  };
  const set = async (on) => {
    setStep("");
    setBusy(true);
    onStatus(on ? "Checking the sandbox…" : ""); // WSL can take a few seconds to start
    try { await change(on); }
    catch (e) { onStatus(e.message); }
    finally { setBusy(false); }
  };

  if (!info) return null;
  const on = info.isolation === "container";
  return <>
    <label className="switch" title={on ? "Code in this workflow runs in the sandbox" : "Code in this workflow runs on this PC"}>
      <input type="checkbox" role="switch" checked={on} disabled={busy} onChange={() => (on ? setStep("warn") : set(true))} />
      Sandbox {on ? "on" : "off"}
    </label>
    {step === "warn" && <div className="backdrop"><section className="dialog" role="alertdialog" aria-label="Turn the sandbox off?">
      <h2>Turn the sandbox off for {ws}?</h2>
      <p>Code in this workflow will run on this PC. It could read your files and use the internet. It can change files only in this workspace's folder, and it can't reach CitrusDesk itself. Risky code still asks you first.</p>
      <div className="buttons"><button autoFocus onClick={() => setStep("")}>Keep it on</button>
        <button onClick={() => (info.purpose === "roe-eval" ? setStep("passkey") : set(false))}>{info.purpose === "roe-eval" ? "Continue" : "Turn off"}</button></div>
    </section></div>}
    {step === "passkey" && <div className="backdrop"><PasskeyForm ws={ws} onKeep={() => setStep("")} onOff={(key) => change(false, key)} /></div>}
  </>;
}