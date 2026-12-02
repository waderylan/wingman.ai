import { useState } from "react";
import { api } from "../api.js";
import { Icon } from "../icons.jsx";
import { WorkingIndicator } from "../components/controls.jsx";

function Key({ label, value }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
    } catch { /* The key can still be selected by hand. */ }
  };
  return <div className="setup-row connect-key">
    <div className="grow setup-text">
      <div className="setup-title">{label}</div>
      <code className="connect-key-value">{value}</code>
    </div>
    <button type="button" className="btn" onClick={copy}>Copy{copied && <Icon name="check" />}</button>
  </div>;
}

// The steps that connect a person's own agent: its address, then its two keys and Check. `onConnected` gets the
// connect id once Check passes and may throw to show a reason; `reconnect` ties the keys to the signed-in account.
// Keys live in this component only.
export function ConnectSteps({ onConnected, onBack, reconnect = false }) {
  const [url, setUrl] = useState("");
  const [keys, setKeys] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [help, setHelp] = useState(false);
  const [connected, setConnected] = useState(false);
  const fail = (err) => setError(err.message);
  const submitAddress = async (event) => {
    event.preventDefault();
    if (!url.trim() || busy) return;
    setBusy(true);
    setError("");
    try {
      setKeys(await api("/api/connect/keys", { method: "POST", body: { url: url.trim(), reconnect } }));
    } catch (err) {
      fail(err);
    } finally {
      setBusy(false);
    }
  };
  const check = async (event) => {
    event.preventDefault();
    if (busy || connected) return;
    setBusy(true);
    setError("");
    try {
      await api("/api/connect/check", { method: "POST", body: { connect_id: keys.connect_id } });
    } catch (err) {
      if (err.status === 410) setKeys(null);
      fail(err);
      setBusy(false);
      return;
    }
    setConnected(true);
    try {
      await onConnected(keys.connect_id);
    } catch (err) {
      setConnected(false);
      fail(err);
    } finally {
      setBusy(false);
    }
  };
  const back = () => { setError(""); if (keys) setKeys(null); else onBack(); };
  return <div className="setup">
    <div className="setup-top">
      <button type="button" className="btn ghost" disabled={busy} onClick={back}><Icon name="chevron-left" />Back</button>
      <span />
    </div>
    {!keys ? <form className="setup-step" onSubmit={submitAddress}>
      <div className="setup-head"><h1>Connect my own</h1></div>
      <input className="input" inputMode="url" aria-label="Address" placeholder="https://…" value={url} disabled={busy} autoFocus required
        autoCapitalize="none" spellCheck={false} onChange={(event) => { setUrl(event.target.value); setError(""); }} />
      {error && <p role="alert" className="small text-bad">{error}</p>}
      <div className="setup-actions"><button className="btn primary" disabled={busy || !url.trim()}>Continue</button></div>
    </form> : <form className="setup-step" onSubmit={check}>
      <div className="setup-head">
        <div className="connect-title"><h1>{keys.name}</h1>
          <button type="button" className="btn ghost icon-only" aria-label="What to do with these keys" aria-expanded={help}
            onClick={() => setHelp(!help)}><Icon name="circle-help" /></button>
        </div>
        {help && <p className="connect-help">Add these keys to your agent's settings. It should accept the Groups key for plan checks and the Chat key for chat, and refuse any other key. Then press Check.</p>}
      </div>
      <div>
        <Key label="Groups key" value={keys.groups_key} />
        {keys.chat_key && <Key label="Chat key" value={keys.chat_key} />}
      </div>
      {busy && !connected && <WorkingIndicator />}
      {connected && <p role="status" className="connect-done">Connected</p>}
      {error && <p role="alert" className="small text-bad">{error}</p>}
      <div className="setup-actions"><button className="btn primary" disabled={busy || connected}>Check</button></div>
    </form>}
  </div>;
}
