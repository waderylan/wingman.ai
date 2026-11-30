import { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { api, setCsrf } from "./api.js";
import { groupTitle } from "./conversation.js";
import { groupStatus } from "./format.js";
import { Icon } from "./icons.jsx";
import { GroupMark, Link, Status, ThemeToggle, usePath, usePoll } from "./ui.jsx";
import { GroupView } from "./screens/GroupView.jsx";
import { SignIn } from "./screens/SignIn.jsx";
import "./styles.css";

function Groups({ me, onSignOut }) {
  const path = usePath().split("?")[0];
  const groupId = path.match(/^\/groups\/([^/]+)$/)?.[1];
  const home = usePoll("/api/home", 3);
  const group = usePoll(groupId ? `/api/groups/${groupId}` : null, 2);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const act = async (action, body) => {
    setBusy(true);
    setError("");
    try {
      const route = action === "decide" ? "/api/decide" : action === "reopen" ? "/api/reopen" : `/api/groups/${groupId}/${action}`;
      await api(route, { method: "POST", body: { ...body, group_id: groupId } });
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
      home.reload();
      group.reload();
    }
  };
  const waiting = new Set(home.data?.pending.map((p) => p.group_id));
  return <main className="participant-page">
    <header className="participant-header"><Link to="/" className="wordmark">Groups</Link><span className="grow muted">{me.name}</span>
      <span className="small faint">Simulated data</span>
      <ThemeToggle />
      <button className="btn ghost icon-only" aria-label="Sign out" onClick={onSignOut}><Icon name="log-out" /></button>
    </header>
    {groupId ? group.error?.status === 403 || group.error?.status === 404 ? <div className="empty">Not found</div>
      : group.data && group.data.group.id === groupId ? <GroupView key={groupId} data={group.data} me={me} home={home.data}
        busy={busy} error={error || (group.error && "Connection lost. Reconnecting…")}
        onAction={act} onReload={group.reload} sharingAvailable={false} />
      : <div className="empty">{group.error ? "Could not load this group" : "Loading group"}</div>
      : <section className="section"><h1>Your groups</h1>
        {home.error && <div role="alert" className="banner bad">Could not load groups</div>}
        {home.data && <div className="list">{home.data.groups.map((g) => <Link key={g.id} to={`/groups/${g.id}`} className="item">
          <GroupMark group={g} title={groupTitle(g, me.id)} timeZone={me.timezone} size="sm" /><span className="grow">{groupTitle(g, me.id)}</span>
          <Status status={groupStatus(g, { waiting: waiting.has(g.id) })} /><Icon name="chevron-right" />
        </Link>)}</div>}
        {home.data?.groups.length === 0 && <div className="empty">No groups</div>}
      </section>}
  </main>;
}

function App() {
  const [me, setMe] = useState(undefined);
  const load = async () => {
    try {
      const value = await api("/api/me");
      setCsrf(value.csrf);
      setMe(value);
    } catch { setMe(null); }
  };
  useEffect(() => {
    load();
    const out = () => setMe(null);
    window.addEventListener("signed-out", out);
    return () => window.removeEventListener("signed-out", out);
  }, []);
  if (me === undefined) return null;
  if (me === null) return <SignIn onSignedIn={load} />;
  return <Groups me={me} onSignOut={async () => {
    await api("/api/session", { method: "DELETE" });
    setMe(null);
  }} />;
}

createRoot(document.getElementById("root")).render(<App />);
