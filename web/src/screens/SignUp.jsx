import { useState } from "react";
import { api } from "../api.js";

export function SignUp({ onSignedIn, onSignIn }) {
  const [name, setName] = useState("");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      await api("/api/signup", {
        method: "POST",
        body: { display_name: name.trim(), username, password, timezone: Intl.DateTimeFormat().resolvedOptions().timeZone },
      });
      onSignedIn();
    } catch (err) {
      setError(typeof err.detail === "string" && err.status >= 400 && err.status < 500 ? err.detail
        : "Could not create the account. Try again.");
      setBusy(false);
    }
  };
  const change = (set) => (e) => { set(e.target.value); setError(""); };
  return (
    <div className="signin">
      <form onSubmit={submit}>
        <div className="wordmark">Groups</div>
        <h1>Create an account</h1>
        <input className="input" aria-label="Your name" placeholder="Your name" value={name} onChange={change(setName)}
          autoComplete="name" maxLength={60} autoFocus required />
        <input className="input" aria-label="Username" placeholder="Username" value={username}
          onChange={(e) => { setUsername(e.target.value.toLowerCase()); setError(""); }}
          autoComplete="username" autoCapitalize="none" spellCheck={false} maxLength={32}
          aria-describedby="username-hint" required />
        <span className="small muted" id="username-hint">Lowercase letters, numbers, and hyphens.</span>
        <input className="input" type="password" aria-label="Password" placeholder="Password" value={password}
          onChange={change(setPassword)} autoComplete="new-password" minLength={8} aria-describedby="password-hint" required />
        <span className="small muted" id="password-hint">At least 8 characters.</span>
        {error && <p className="small text-bad" role="alert">{error}</p>}
        <button className="btn primary lg" disabled={busy || !name.trim() || !username || password.length < 8}>Create account</button>
        <button type="button" className="btn ghost" onClick={onSignIn}>I already have an account</button>
      </form>
    </div>
  );
}
