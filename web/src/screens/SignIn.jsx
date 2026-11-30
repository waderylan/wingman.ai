import { useEffect, useState } from "react";
import { api } from "../api.js";

export function SignIn({ onSignedIn }) {
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [invalid, setInvalid] = useState(false);
  const [busy, setBusy] = useState(false);
  useEffect(() => { api("/api/hello").then((d) => setName(d.name)).catch(() => {}); }, []);
  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError(""); setInvalid(false);
    try {
      await api("/api/session", { method: "POST", body: { password } });
      onSignedIn();
    } catch (err) {
      const rejected = err.status === 401 || err.status === 403;
      setInvalid(rejected);
      setError(rejected ? "Incorrect password" : err.status === 429 ? "Too many attempts. Try again later." : "Could not connect. Try again.");
      setBusy(false);
    }
  };
  return (
    <div className="signin">
      <form onSubmit={submit}>
        <div className="wordmark">Groups</div>
        <h1>{name ? `Welcome back, ${name}` : "Welcome back"}</h1>
        <input className={`input ${invalid ? "invalid" : ""}`} type="password" aria-label="Password" placeholder="Password"
          aria-invalid={invalid || undefined} aria-describedby={error ? "signin-error" : undefined}
          value={password} onChange={(e) => { setPassword(e.target.value); setError(""); setInvalid(false); }} autoComplete="current-password" autoFocus required />
        {error && <p className="small text-bad" role="alert" id="signin-error">{error}</p>}
        <button className="btn primary lg" disabled={busy || !password}>Sign in</button>
        <span className="small faint signin-note">Simulated data</span>
      </form>
    </div>
  );
}
