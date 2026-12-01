import { useEffect, useState } from "react";
import { api } from "../api.js";

// The service signs in by username and password. An app that serves a single owner (a plug-in's approvals app)
// names that owner in /api/hello and takes only the password.
export function SignIn({ onSignedIn, onSignUp }) {
  const [owner, setOwner] = useState(null);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [invalid, setInvalid] = useState(false);
  const [busy, setBusy] = useState(false);
  useEffect(() => { api("/api/hello").then((d) => setOwner(d.name ?? null)).catch(() => {}); }, []);
  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError(""); setInvalid(false);
    try {
      await api("/api/session", { method: "POST", body: owner ? { password } : { username: username.trim(), password } });
      onSignedIn();
    } catch (err) {
      const rejected = err.status === 401 || err.status === 403;
      setInvalid(rejected);
      setError(rejected ? (owner ? "Incorrect password" : "Incorrect username or password")
        : err.status === 429 ? "Too many attempts. Try again later."
        : err.status === 503 ? "Your account is not available yet. Try again shortly."
        : "Could not connect. Try again.");
      setBusy(false);
    }
  };
  const clear = (set) => (e) => { set(e.target.value); setError(""); setInvalid(false); };
  return (
    <div className="signin">
      <form onSubmit={submit}>
        <div className="wordmark">Groups</div>
        <h1>{owner ? `Welcome back, ${owner}` : "Sign in"}</h1>
        {!owner && <input className={`input ${invalid ? "invalid" : ""}`} aria-label="Username" placeholder="Username"
          aria-invalid={invalid || undefined} value={username} onChange={clear(setUsername)}
          autoComplete="username" autoCapitalize="none" spellCheck={false} autoFocus required />}
        <input className={`input ${invalid ? "invalid" : ""}`} type="password" aria-label="Password" placeholder="Password"
          aria-invalid={invalid || undefined} aria-describedby={error ? "signin-error" : undefined}
          value={password} onChange={clear(setPassword)} autoComplete="current-password" autoFocus={Boolean(owner)} required />
        {error && <p className="small text-bad" role="alert" id="signin-error">{error}</p>}
        <button className="btn primary lg" disabled={busy || !password || (!owner && !username.trim())}>Sign in</button>
        {onSignUp && !owner && <button type="button" className="btn ghost" onClick={onSignUp}>Create an account</button>}
        {owner && <span className="small faint signin-note">Simulated data</span>}
      </form>
    </div>
  );
}
