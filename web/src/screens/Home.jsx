import { useEffect, useState } from "react";
import { api } from "../api.js";
import { groupStatus, relativeTime } from "../format.js";
import { Icon } from "../icons.jsx";
import { useApp } from "../main.jsx";
import { groupSummary, groupTitle } from "../conversation.js";
import { getHomeDraft, startFromHome } from "../start.js";
import { Avatars, ConfirmCard, Link, navigate, Status, GroupMark } from "../ui.jsx";
import "./Home.css";

function Row({ title, asks, children }) {
  return (
    <div className="item">
      <div className="grow">
        <div className="truncate" style={{ fontWeight: 500 }}>{title}</div>
        <div className="small muted">{asks}</div>
      </div>
      <div className="row">{children}</div>
    </div>
  );
}

export function Home() {
  const { home, reloadHome, domains, me } = useApp();
  const titleFor = (id, fallback) => {
    const group = home?.groups.find((g) => g.id === id);
    return group ? groupTitle(group, me.id) : fallback;
  };
  const [busy, setBusy] = useState(null);
  const composerKey = `home-composer:${me.id}`;
  const [message, setMessage] = useState(() => {
    try { return sessionStorage.getItem(composerKey) ?? ""; }
    catch { return ""; }
  });
  const [startError, setStartError] = useState("");
  const [actionError, setActionError] = useState("");
  useEffect(() => {
    try { sessionStorage.setItem(composerKey, message); }
    catch { setStartError("Browser storage is unavailable. Allow site data, then try again."); }
  }, [composerKey, message]);
  const start = (intent, text = "") => {
    try {
      const url = startFromHome(me.id, intent, text);
      if (intent === "message") sessionStorage.removeItem(composerKey);
      navigate(url);
    } catch {
      setStartError("The conversation could not open. Allow site data, then try again.");
    }
  };
  const submit = (event) => {
    event.preventDefault();
    if (message.trim()) start("message", message);
  };
  const act = async (key, path, body) => {
    setBusy(key);
    setActionError("");
    try {
      await api(path, { method: "POST", body });
    } catch (error) {
      setActionError(error.message);
    } finally {
      setBusy(null);
      reloadHome();
    }
  };
  if (!home) return null;
  const draft = getHomeDraft(me.id);
  const waiting = new Set(home.approvals.map((a) => a.group_id));
  const rows = [
    ...home.groups.filter((g) => g.suggested_request).map((g) => <Link key={`suggestion-${g.id}`} to={`/groups/${g.id}`} className="item">
      <div className="grow"><div style={{ fontWeight: 500 }}>{titleFor(g.id, g.title)}</div>
        <div className="small muted">Review proposed terms</div></div><Icon name="chevron-right" />
    </Link>),
    ...(home.questions ?? []).map((q) => <Link key={q.id} to={`/groups/${q.group_id}`} className="item">
      <div className="grow"><div style={{ fontWeight: 500 }}>{titleFor(q.group_id, "Group")}</div>
        <div className="small muted">{q.question}</div></div><Icon name="chevron-right" />
    </Link>),
    ...home.approvals.map((a) => (
      a.unsent ? <Row key={`a-${a.thread_id}`} title={titleFor(a.group_id, a.group_title)} asks="Not sent">
        <button className="btn" disabled={busy === a.thread_id}
            onClick={() => act(a.thread_id, `/api/groups/${a.group_id}/decide`, { proposal_id: a.proposal_id, decision: "approve" })}>Send</button>
      </Row> : <Link key={`a-${a.thread_id}`} to={`/groups/${a.group_id}`} className="item">
        <div className="grow"><div style={{ fontWeight: 500 }}>{titleFor(a.group_id, a.group_title)}</div><div className="small muted">Approve plan</div></div>
        <Icon name="chevron-right" />
      </Link>
    )),
    ...home.reopen.map((r) => (
      <Row key={`r-${r.group_id}`} title={titleFor(r.group_id, r.group_title)} asks="Your information changed. Reopen?">
        <button className="btn" disabled={busy === r.group_id} onClick={() => act(r.group_id, `/api/groups/${r.group_id}/reopen`, { reopen: false })}>Keep</button>
        <button className="btn primary" disabled={busy === r.group_id} onClick={() => act(r.group_id, `/api/groups/${r.group_id}/reopen`, { reopen: true })}>Reopen</button>
      </Row>
    )),
    ...home.lockouts.map((l) => (
      <Row key={`l-${l.group_id}`} title={l.title} asks="Sharing paused">
        <button className="btn" disabled={busy === l.group_id} onClick={() => act(l.group_id, `/api/lockouts/${l.group_id}/reset`)}>Resume</button>
      </Row>
    )),
  ];
  return (
    <div className={`home-page ${rows.length || home.confirmations.length ? "home-has-decisions" : ""}`}>
      {(rows.length > 0 || home.confirmations.length > 0) && (
        <section className="section home-decisions" aria-labelledby="home-decisions-title">
          <h2 id="home-decisions-title"><span className="dot accent" />Needs you</h2>
          {rows.length > 0 && <div className="list">{rows}</div>}
          {home.confirmations.map((c) => <ConfirmCard key={c.thread_id} item={c} domains={domains} onDone={reloadHome} />)}
        </section>
      )}
      {actionError && <p role="alert" className="small text-bad">{actionError}</p>}
      <section className="home-start" aria-labelledby="home-start-title">
        <h1 id="home-start-title">What would you like to do?</h1>
        <form className="home-composer" onSubmit={submit}>
          <label className="sr" htmlFor="home-message">Describe a plan</label>
          <textarea id="home-message" name="message" rows={3} maxLength={2000} autoComplete="off"
            aria-describedby={startError ? "home-start-error" : undefined}
            placeholder="Describe a plan you have in mind…" value={message}
            onChange={(event) => setMessage(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
                event.preventDefault();
                if (message.trim()) start("message", message);
              }
            }} />
          <div className="home-composer-actions">
            <button className="btn primary home-submit" disabled={!message.trim()}>Start<Icon name="arrow-up" /></button>
          </div>
        </form>
        {startError && <p id="home-start-error" role="alert" className="small text-bad">{startError}</p>}
        <div className="home-starters" role="group" aria-label="Start a conversation">
          <button type="button" onClick={() => start("plan")}><Icon name="message-square" />Plan with friends</button>
          <button type="button" onClick={() => start("ideas")}><Icon name="globe" />Find ideas</button>
          <button type="button" onClick={() => start("check")}><Icon name="calendar" />Check my plans</button>
        </div>
        {draft && <Link to={draft.url} className="home-resume"><Icon name="file-text" />
          <span className="home-resume-label">Resume draft</span><span className="home-draft-title">{draft.title}</span><Icon name="chevron-right" />
        </Link>}
      </section>
      <section className="section home-groups" aria-labelledby="home-groups-title">
        <div className="home-section-heading"><h2 id="home-groups-title">Your groups</h2>
          {home.groups.length > 0 && <span className="small muted">{new Intl.NumberFormat().format(home.groups.length)}</span>}
        </div>
        {home.groups.length === 0 ? <div className="home-empty">No groups yet</div> : (
          <div className="list home-group-list">
            {home.groups.map((g) => { const summary = groupSummary(g, me.timezone); return (
              <Link key={g.id} to={`/groups/${g.id}`} className={`item home-group ${g.state === "Agreed" ? "agreed-group" : ""}`}>
                <GroupMark group={g} title={groupTitle(g, me.id)} timeZone={me.timezone} />
                <div className="grow home-group-details">
                  <div className="home-group-title">{groupTitle(g, me.id)}</div>
                  {g.state === "Blocked" ? <>
                    <div className="small text-bad group-summary">{summary.action || "No plan found"}</div>
                    {summary.plan && <div className="small muted group-summary">Last plan · {summary.plan}</div>}
                  </> : <>
                    <div className="small muted group-summary">{summary.plan || g.domain_title}</div>
                    {summary.action && <div className="small group-summary text-accent">{summary.action}</div>}
                  </>}
                </div>
                <div className="home-group-status"><Status status={groupStatus(g, { waiting: waiting.has(g.id) })} /></div>
                <span className="hide-sm home-group-members"><Avatars names={g.members.map((m) => m.name)} /></span>
                <span className="small muted hide-sm home-group-time">{relativeTime(g.updated_at)}</span>
              </Link>
            ); })}
          </div>
        )}
      </section>
    </div>
  );
}
