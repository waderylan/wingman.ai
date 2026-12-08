import { useState } from "react";
import { api } from "../api.js";
import { Wordmark } from "../components/controls.jsx";
import { Icon } from "../icons.jsx";
import { ConnectSteps } from "./Connect.jsx";
import "./Setup.css";

const timezone = () => Intl.DateTimeFormat().resolvedOptions().timeZone;

export function SignUp({ onSignedIn, onSignIn }) {
  const [stage, setStage] = useState("account");
  const [name, setName] = useState("");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const reason = (err) => typeof err.detail === "string" && err.status >= 400 && err.status < 500 ? err.detail
    : "Could not create the account. Try again.";
  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      const { available } = await api("/api/usernames/check", { method: "POST", body: { username } });
      if (available) setStage("choose");
      else setError("That username is taken");
    } catch (err) {
      setError(reason(err));
    } finally {
      setBusy(false);
    }
  };
  const signUp = async (representative, connectId) => {
    await api("/api/signup", {
      method: "POST",
      body: { display_name: name.trim(), username, password, timezone: timezone(), representative,
        ...(connectId ? { connect_id: connectId } : {}) },
    });
    onSignedIn(representative);
  };
  const setUpHere = async () => {
    setBusy(true);
    setError("");
    try {
      await signUp("hosted");
    } catch (err) {
      if (err.status === 409) setStage("account");
      setError(reason(err));
      setBusy(false);
    }
  };
  const connected = async (connectId) => {
    try {
      await signUp("connected", connectId);
    } catch (err) {
      throw new Error(reason(err));
    }
  };
  const change = (set) => (e) => { set(e.target.value); setError(""); };
  if (stage === "connect") {
    return <div className="signin"><div className="signin-card">
      <ConnectSteps onConnected={connected} onBack={() => setStage("choose")} />
    </div></div>;
  }
  if (stage === "choose") {
    return <div className="signin"><div className="signin-card choose"><div className="setup">
      <div className="setup-top">
        <button type="button" className="btn ghost" disabled={busy} onClick={() => { setError(""); setStage("account"); }}>
          <Icon name="chevron-left" />Back
        </button>
        <span />
      </div>
      <div className="setup-step">
        <div className="setup-head"><h1>Your representative</h1></div>
        <div className="choices">
          <button type="button" className="choice g1" disabled={busy} onClick={setUpHere}>Set one up here</button>
          <button type="button" className="choice g2" disabled={busy} onClick={() => setStage("connect")}>Connect my own</button>
        </div>
        {error && <p className="small text-bad" role="alert">{error}</p>}
      </div>
    </div></div></div>;
  }
  return (
    <div className="signin">
      <form onSubmit={submit}>
        <div className="wordmark"><Wordmark /></div>
        <h1>Create an account</h1>
        <input className="input" aria-label="Your name" placeholder="Your name" value={name} onChange={change(setName)}
          autoComplete="name" maxLength={60} autoFocus required />
        <input className="input" aria-label="Username" placeholder="Username" value={username}
          onChange={(e) => { setUsername(e.target.value.toLowerCase()); setError(""); }}
          autoComplete="username" autoCapitalize="none" spellCheck={false} maxLength={32}
          aria-describedby="username-hint" required />
        <span className="small muted" id="username-hint">Lowercase letters, numbers, and hyphens.</span>
        <input className="input" type="password" aria-label="Password" placeholder="Password" value={password}
          onChange={change(setPassword)} autoComplete="new-password" required />
        {error && <p className="small text-bad" role="alert">{error}</p>}
        <button className="btn primary lg" disabled={busy || !name.trim() || !username || !password}>Continue</button>
        <button type="button" className="btn ghost" onClick={onSignIn}>I already have an account</button>
      </form>
    </div>
  );
}
