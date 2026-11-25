import { useEffect, useState } from "react";
import { api } from "../api.js";

export function SignIn({ onSignedIn }) {
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState(false);
  useEffect(() => { api("/api/hello").then((d) => setName(d.name)).catch(() => {}); }, []);
  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    try {
      await api("/api/session", { method: "POST", body: { password } });
      onSignedIn();
    } catch {
      setFailed(true);
      setBusy(false);
    }
  };
  return (
    <div className="signin">
      <form onSubmit={submit}>
        <div className="wordmark">Groups</div>
        <h1>{name}</h1>
        <input className={`input ${failed ? "invalid" : ""}`} type="password" aria-label="Password" placeholder="Password"
          value={password} onChange={(e) => { setPassword(e.target.value); setFailed(false); }} autoFocus required />
        <button className="btn primary lg" disabled={busy || !password}>Sign in</button>
        <span className="small faint" style={{ textAlign: "center", marginTop: 12 }}>Simulated data</span>
      </form>
    </div>
  );
}
