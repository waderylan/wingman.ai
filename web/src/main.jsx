import { createContext, useContext, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { api, setCsrf } from "./api.js";
import { Icon } from "./icons.jsx";
import { Avatar, Link, usePath, usePoll } from "./ui.jsx";
import { CalendarPage } from "./screens/Calendar.jsx";
import { ChatPage } from "./screens/Chat.jsx";
import { GroupPage } from "./screens/Group.jsx";
import { Home } from "./screens/Home.jsx";
import { NewGroup } from "./screens/NewGroup.jsx";
import { NotesPage } from "./screens/Notes.jsx";
import { RulesPage } from "./screens/Rules.jsx";
import { SignIn } from "./screens/SignIn.jsx";
import "./styles.css";
import "./screens/Chat.css";
import "./screens/Calendar.css";
import "./screens/Notes.css";
import "./screens/Rules.css";

const AppContext = createContext(null);
export const useApp = () => useContext(AppContext);

const TABS = [
  { to: "/", label: "Home", icon: "home" },
  { to: "/calendar", label: "Calendar", icon: "calendar" },
  { to: "/notes", label: "Notes", icon: "file-text" },
  { to: "/chat", label: "Chat", icon: "message-square" },
];

function route(location) {
  const path = location.split("?")[0];
  const group = path.match(/^\/groups\/([^/]+)$/);
  const note = path.match(/^\/notes\/(\d+)$/);
  if (group) return { screen: <GroupPage groupId={decodeURIComponent(group[1])} />, tab: "/", title: "Group", wide: true };
  if (path === "/new") return { screen: <NewGroup key={location} />, tab: "/", title: new URLSearchParams(window.location.search).has("edit") ? "Edit request" : "New group" };
  if (path === "/calendar") return { screen: <CalendarPage />, tab: "/calendar", title: "Calendar", wide: true, bare: true };
  if (path === "/notes" || note) return { screen: <NotesPage noteId={note?.[1]} />, tab: "/notes", title: "Notes", bare: true };
  if (path === "/chat") return { screen: <ChatPage key={location} />, tab: "/chat", title: "Chat", bare: true };
  if (path === "/rules") return { screen: <RulesPage />, tab: "/rules", title: "Rules", wide: true };
  return { screen: <Home />, tab: "/", title: "Home" };
}

function needsYou(home) {
  if (!home) return 0;
  return (home.approvals?.length ?? 0) + (home.reopen?.length ?? 0) + (home.confirmations?.length ?? 0)
    + (home.lockouts?.length ?? 0) + (home.questions?.length ?? 0);
}

function Shell({ me, signOut }) {
  const path = usePath();
  const home = usePoll("/api/home", 3);
  const domains = usePoll("/api/domains", 0);
  const { screen, tab, title, wide, bare } = route(path);
  const count = needsYou(home.data);
  const nav = (t) => (
    <Link key={t.to} to={t.to} className="nav" aria-current={tab === t.to ? "page" : undefined}>
      <Icon name={t.icon} />{t.label}{t.to === "/" && count > 0 && <span className="count">{count}</span>}
    </Link>
  );
  return (
    <AppContext.Provider value={{ me, home: home.data, reloadHome: home.reload, domains: domains.data?.domains }}>
      <div className="shell">
        <a className="skip-link" href="#main-content">Skip to content</a>
        <aside className="sidebar">
          <div className="wordmark">Groups</div>
          {TABS.map(nav)}
          {nav({ to: "/rules", label: "Rules", icon: "list-checks" })}
          <div className="foot">
            {home.data?.offline && <span className="small muted">Offline</span>}
            <div className="row">
              <Avatar name={me.name} />
              <span className="grow truncate">{me.name}</span>
              <button className="btn ghost icon-only" aria-label="Sign out" onClick={signOut}><Icon name="log-out" /></button>
            </div>
            <span className="small faint">Simulated data</span>
          </div>
        </aside>
        <header className="topbar">
          <span className="title">{title}</span>
          {home.data?.offline && <span className="small muted">Offline</span>}
          <Link to="/rules" className="btn ghost icon-only" aria-label="Rules"><Icon name="list-checks" /></Link>
          <button className="btn ghost icon-only" aria-label="Sign out" onClick={signOut}><Icon name="log-out" /></button>
        </header>
        <main id="main-content" className="main" tabIndex={-1}>
          {bare ? screen : <div className={`content ${wide ? "wide" : ""}`}>{screen}</div>}
        </main>
        <nav className="tabbar">
          {TABS.map((t) => (
            <Link key={t.to} to={t.to} aria-current={tab === t.to ? "page" : undefined}>
              <Icon name={t.icon} />{t.label}
              {t.to === "/" && count > 0 && <span className="badge-dot" />}
            </Link>
          ))}
        </nav>
      </div>
    </AppContext.Provider>
  );
}

function App() {
  const [me, setMe] = useState(undefined);
  const load = async () => {
    try {
      const value = await api("/api/me");
      setCsrf(value.csrf);
      setMe(value);
    } catch {
      setMe(null);
    }
  };
  useEffect(() => {
    load();
    const out = () => setMe(null);
    window.addEventListener("signed-out", out);
    return () => window.removeEventListener("signed-out", out);
  }, []);
  if (me === undefined) return null;
  if (me === null) return <SignIn onSignedIn={load} />;
  const signOut = async () => {
    await api("/api/session", { method: "DELETE" }).catch(() => {});
    setMe(null);
  };
  return <Shell me={me} signOut={signOut} />;
}

createRoot(document.getElementById("root")).render(<App />);
