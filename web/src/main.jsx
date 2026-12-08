import { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { api, setCsrf } from "./api.js";
import { AppContext } from "./context.js";
import { Icon } from "./icons.jsx";
import { reachable, tabsFor } from "./nav.js";
import { Link, navigate, usePath } from "./navigation.jsx";
import { ThemeToggle, Wordmark } from "./components/controls.jsx";
import { usePoll } from "./hooks.js";
import { CalendarPage } from "./screens/Calendar.jsx";
import { ChatPage } from "./screens/Chat.jsx";
import { FriendsPage } from "./screens/Friends.jsx";
import { GroupPage } from "./screens/Group.jsx";
import { Home } from "./screens/Home.jsx";
import { PlanningChat } from "./screens/PlanningChat.jsx";
import { NewGroup } from "./screens/NewGroup.jsx";
import { NotesPage } from "./screens/Notes.jsx";
import { ReconnectPage, AccountAvatar } from "./screens/Representative.jsx";
import { RulesPage } from "./screens/Rules.jsx";
import { SignIn } from "./screens/SignIn.jsx";
import { SetupPage } from "./screens/Setup.jsx";
import { SignUp } from "./screens/SignUp.jsx";
import "./styles.css";
import "./screens/Chat.css";
import "./screens/Calendar.css";
import "./screens/Notes.css";
import "./screens/Rules.css";

function route(location, me) {
  const path = location.split("?")[0];
  if (!reachable(path, me)) return { screen: <Home />, tab: "/" };
  const group = path.match(/^\/groups\/([^/]+)$/);
  const note = path.match(/^\/notes\/(\d+)$/);
  if (group) return { screen: <GroupPage groupId={decodeURIComponent(group[1])} />, tab: "/", bare: true };
  const planning = path.match(/^\/groups\/([^/]+)\/planning$/);
  if (planning) return { screen: <PlanningChat groupId={decodeURIComponent(planning[1])} />, tab: "/" };
  if (path === "/new") return { screen: <NewGroup key={location} />, tab: "/" };
  if (path === "/calendar") return { screen: <CalendarPage />, tab: "/calendar", wide: true, bare: true };
  if (path === "/notes" || note) return { screen: <NotesPage noteId={note?.[1]} />, tab: "/notes", bare: true };
  if (path === "/chat") return { screen: <ChatPage key={location} />, tab: "/chat", bare: true };
  if (path === "/friends") return { screen: <FriendsPage />, tab: "/friends" };
  if (path === "/setup") return { screen: <SetupPage />, tab: "/" };
  if (path === "/reconnect") return { screen: <ReconnectPage />, tab: "/" };
  if (path === "/rules") return { screen: <RulesPage />, tab: "/rules", wide: true };
  return { screen: <Home />, tab: "/" };
}

function needsYou(home) {
  if (!home) return 0;
  return (home.approvals?.length ?? 0) + (home.reopen?.length ?? 0) + (home.confirmations?.length ?? 0)
    + (home.lockouts?.length ?? 0) + (home.questions?.length ?? 0) + (home.friend_requests?.length ?? 0);
}

function Shell({ me: signedIn, signOut }) {
  // The profile can change under an open tab, such as the timezone after the owner's app restarts.
  const profile = usePoll("/api/me", 30);
  const me = profile.data ?? signedIn;
  const path = usePath();
  const home = usePoll("/api/home", 3);
  const domains = usePoll("/api/domains", 0);
  const { screen, tab, wide, bare } = route(path, me);
  const count = needsYou(home.data);
  const badge = (to) => to === "/" ? count : to === "/friends" ? home.data?.friend_requests?.length ?? 0 : 0;
  const links = tabsFor(me);
  const current = (t) => tab === t.to ? "page" : undefined;
  return (
    <AppContext.Provider value={{ me, reloadMe: profile.reload, home: home.data, reloadHome: home.reload, domains: domains.data?.domains }}>
      <div className="shell">
        <header className="topnav">
          <Link to="/" className="wordmark"><Wordmark /></Link>
          <nav className="topnav-links" aria-label="Main">
            {links.map((t) => <Link key={t.to} to={t.to} className="nav" aria-current={current(t)}>
              {t.label}{badge(t.to) > 0 && <span className="count">{badge(t.to)}</span>}
            </Link>)}
          </nav>
          <div className="account">
            {home.data?.offline && <span className="small muted">Offline</span>}
            <ThemeToggle />
            <AccountAvatar />
            <span className="account-name hide-sm">{me.name}</span>
            <button className="btn ghost icon-only" aria-label="Sign out" onClick={signOut}><Icon name="log-out" /></button>
          </div>
        </header>
        <main className="main">
          {bare ? screen : <div className={`content ${wide ? "wide" : ""}`}>{screen}</div>}
        </main>
        <nav className="tabbar" aria-label="Main">
          {links.map((t) => (
            <Link key={t.to} to={t.to} aria-current={current(t)}>
              <Icon name={t.icon} />{t.label}
              {badge(t.to) > 0 && <span className="count">{badge(t.to)}</span>}
            </Link>
          ))}
        </nav>
      </div>
    </AppContext.Provider>
  );
}

function App() {
  const [me, setMe] = useState(undefined);
  const [creating, setCreating] = useState(false);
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
  if (me === null) {
    return creating ? <SignUp onSignedIn={async (kind) => { await load(); navigate(kind === "connected" ? "/setup?step=friends" : "/setup"); }} onSignIn={() => setCreating(false)} />
      : <SignIn onSignedIn={load} onSignUp={() => setCreating(true)} />;
  }
  const signOut = async () => {
    await api("/api/session", { method: "DELETE" }).catch(() => {});
    setMe(null);
  };
  return <Shell me={me} signOut={signOut} />;
}

createRoot(document.getElementById("root")).render(<App />);
