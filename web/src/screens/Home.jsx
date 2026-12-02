import { useEffect, useState } from "react";
import { api } from "../api.js";
import { groupStatus, groupTone, relativeTime, windowOf } from "../format.js";
import { Icon } from "../icons.jsx";
import { useApp } from "../context.js";
import { isConnected } from "../nav.js";
import { groupSummary, groupTitle } from "../conversation.js";
import { getHomeDraft, startFromHome } from "../start.js";
import { frequentFriends, homeSuggestions } from "../suggest.js";
import { Avatar, Avatars, Status, ToLine } from "../components/controls.jsx";
import { ConfirmCard } from "../components/decisions.jsx";
import { GroupMark, PlanProgress } from "../components/plans.jsx";
import { Link, navigate } from "../navigation.jsx";
import { WebSearchToggle } from "../components/research.jsx";
import { useStartContext } from "../hooks.js";
import { SetupCard } from "./Setup.jsx";
import "./Home.css";

const startOf = (group) => {
  const [start] = windowOf(group.proposal_fields) ?? [];
  return start && group.terms?.[start.name] ? new Date(group.terms[start.name]) : null;
};

function Need({ group, person, title, asks, to, timeZone, children }) {
  const body = <>
    {group ? <GroupMark group={group} title={title} timeZone={timeZone} size="sm" /> : null}
    {person ? <Avatar name={person} /> : null}
    <div className="grow"><div className="home-need-title">{title}</div>{asks && <div className="home-need-ask">{asks}</div>}</div>
  </>;
  return to
    ? <Link to={to} className="item home-need">{body}<Icon name="chevron-right" /></Link>
    : <div className="item home-need">{body}<div className="row">{children}</div></div>;
}

function NextUp({ group, me, status }) {
  const title = groupTitle(group, me.id);
  const start = startOf(group);
  const { when, place } = groupSummary(group, me.timezone);
  const time = when.split(", ").slice(2).join(", ") || when;
  return <Link to={`/groups/${group.id}`} className={`home-next ${groupTone(group.id)}`}>
    <div className="home-next-top">
      <h3>{title}</h3>
      <div className="home-next-date">
        <b>{start.toLocaleDateString("en-US", { day: "numeric", timeZone: me.timezone })}</b>
        <span>{["weekday", "month"].map((part) => start.toLocaleDateString("en-US", { [part]: "short", timeZone: me.timezone })).join(", ")}</span>
      </div>
    </div>
    <PlanProgress group={group} compact />
    <div className="home-next-foot">
      <div className="home-next-plan"><p>{time}</p>{place && <p>{place}</p>}</div>
      <div className="home-next-people"><Avatars names={group.members.map((m) => m.name)} /><span>{status.text}</span></div>
    </div>
  </Link>;
}

export function Home() {
  const { home, reloadHome, domains, me } = useApp();
  const titleFor = (id, fallback) => {
    const group = home?.groups.find((g) => g.id === id);
    return group ? groupTitle(group, me.id) : fallback;
  };
  const groupOf = (id) => home?.groups.find((g) => g.id === id);
  const [busy, setBusy] = useState(null);
  const connected = isConnected(me);
  const context = useStartContext(me.id, !connected);
  const composerKey = `home-composer:${me.id}`;
  const [message, setMessage] = useState(() => {
    try { return sessionStorage.getItem(composerKey) ?? ""; }
    catch { return ""; }
  });
  const [startError, setStartError] = useState("");
  const [webSearch, setWebSearch] = useState(false);
  const [actionError, setActionError] = useState("");
  const [withFriends, setWithFriends] = useState([]);
  useEffect(() => {
    try { sessionStorage.setItem(composerKey, message); }
    catch { setStartError("Couldn't use browser storage. Allow site data and try again."); }
  }, [composerKey, message]);
  const start = (intent, text = "") => {
    try {
      const url = startFromHome(me.id, intent, text, intent !== "check" && webSearch, intent === "check" ? [] : withFriends);
      if (intent === "message") sessionStorage.removeItem(composerKey);
      navigate(url);
    } catch {
      setStartError("Couldn't open the conversation. Allow site data and try again.");
    }
  };
  const submit = (event) => {
    event.preventDefault();
    if (message.trim()) start("message", message);
  };
  const act = async (key, path, body, method = "POST") => {
    setBusy(key);
    setActionError("");
    try {
      await api(path, { method, body });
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
  const statusOf = (g) => groupStatus(g, { waiting: waiting.has(g.id) });
  const needs = [
    ...(home.friend_requests ?? []).map((f) => <Need key={`friend-${f.id}`} person={f.name} title={`${f.name} wants to be friends`}>
      <button className="btn" disabled={busy === f.id} onClick={() => act(f.id, `/api/friends/${f.id}`, undefined, "DELETE")}>Decline</button>
      <button className="btn primary" disabled={busy === f.id} onClick={() => act(f.id, `/api/friends/${f.id}/accept`)}>Accept</button>
    </Need>),
    ...home.groups.filter((g) => g.suggested_request).map((g) => <Need timeZone={me.timezone} key={`suggestion-${g.id}`} group={g}
      title={titleFor(g.id, g.title)} asks="Review the suggested changes" to={`/groups/${g.id}`} />),
    ...(home.questions ?? []).map((q) => <Need timeZone={me.timezone} key={q.id} group={groupOf(q.group_id)}
      title={titleFor(q.group_id, "Group")} asks={q.question} to={`/groups/${q.group_id}`} />),
    ...home.approvals.map((a) => a.unsent
      ? <Need timeZone={me.timezone} key={`a-${a.thread_id}`} group={groupOf(a.group_id)} title={titleFor(a.group_id, a.group_title)} asks="Your approval wasn't sent">
        <button className="btn primary" disabled={busy === a.thread_id}
          onClick={() => act(a.thread_id, `/api/groups/${a.group_id}/decide`, { proposal_id: a.proposal_id, decision: "approve" })}>Send</button>
      </Need>
      : <Need timeZone={me.timezone} key={`a-${a.thread_id}`} group={groupOf(a.group_id)} title={titleFor(a.group_id, a.group_title)}
        asks="Approve the plan" to={`/groups/${a.group_id}`} />),
    ...home.reopen.map((r) => <Need timeZone={me.timezone} key={`r-${r.group_id}`} group={groupOf(r.group_id)} title={titleFor(r.group_id, r.group_title)}
      asks="Your information changed. Reopen the plan?">
      <button className="btn" disabled={busy === r.group_id} onClick={() => act(r.group_id, `/api/groups/${r.group_id}/reopen`, { reopen: false })}>Keep</button>
      <button className="btn primary" disabled={busy === r.group_id} onClick={() => act(r.group_id, `/api/groups/${r.group_id}/reopen`, { reopen: true })}>Reopen</button>
    </Need>),
    ...home.lockouts.map((l) => <Need timeZone={me.timezone} key={`l-${l.group_id}`} group={groupOf(l.group_id)} title={l.title} asks="Sharing is paused">
      <button className="btn" disabled={busy === l.group_id} onClick={() => act(l.group_id, `/api/lockouts/${l.group_id}/reset`)}>Resume</button>
    </Need>),
  ];
  const hasNeeds = needs.length > 0 || home.confirmations.length > 0;
  const now = Date.now();
  const next = home.groups.filter((g) => !["Closed", "Blocked"].includes(g.state) && startOf(g) > now)
    .sort((a, b) => startOf(a) - startOf(b))[0];
  const others = home.groups.filter((g) => g !== next);
  const friends = frequentFriends(home.groups, context.users, me.id);
  const ideas = homeSuggestions({ groups: home.groups, users: context.users, events: connected ? null : context.events, me });
  return (
    <div className={`home-page ${hasNeeds ? "with-needs" : ""}`}>
      <div className="home-main">
        {!connected && <SetupCard />}
        <section className="home-start" aria-labelledby="home-start-title">
          <h1 id="home-start-title">What would you like to do?</h1>
          <form className="home-composer" onSubmit={submit}>
            <label className="sr" htmlFor="home-message">Describe a plan</label>
            <textarea id="home-message" name="message" rows={2} maxLength={2000} autoComplete="off"
              aria-describedby={startError ? "home-start-error" : undefined}
              placeholder="Plan anything…" value={message}
              onChange={(event) => setMessage(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
                  event.preventDefault();
                  if (message.trim()) start("message", message);
                }
              }} />
            <WebSearchToggle on={webSearch} onChange={setWebSearch} />
            <button className="btn primary home-submit" aria-label="Start" disabled={!message.trim()}><Icon name="arrow-up" /></button>
          </form>
          {friends.length > 0 && <div className="home-with">
            <ToLine label="With" friends={friends} chosen={withFriends}
              onAdd={(id) => setWithFriends((chosen) => chosen.includes(id) ? chosen : [...chosen, id])}
              onRemove={(id) => setWithFriends((chosen) => chosen.filter((c) => c !== id))} />
          </div>}
          {startError && <p id="home-start-error" role="alert" className="small text-bad">{startError}</p>}
          {ideas.length > 0 && <div className="home-ideas" role="group" aria-label="Suggestions">
            {ideas.map((idea, i) => <button key={idea.key} type="button" className={`home-idea g${(i * 2 + 1) % 6} ${i === 0 ? "featured" : ""}`}
              onClick={() => start("message", idea.message)}>
              <span className="home-idea-lead">{idea.lead}</span>
              <span className="home-idea-title">{idea.title}</span>
              <Icon name="arrow-up" />
            </button>)}
          </div>}
          <div className="home-starters" role="group" aria-label="Start a conversation">
            <button type="button" className="btn" onClick={() => start("plan")}>Plan with friends</button>
            <button type="button" className="btn" onClick={() => start("ideas")}>Find ideas</button>
            {!connected && <button type="button" className="btn" onClick={() => start("check")}>Check my plans</button>}
          </div>
          {draft && <Link to={draft.url} className="home-resume">
            <span className="home-resume-label">Continue your draft</span><span className="home-draft-title">{draft.title}</span><Icon name="chevron-right" />
          </Link>}
        </section>
        {next && <section className="home-section" aria-labelledby="home-next-title">
          <h2 id="home-next-title">Next up</h2>
          <NextUp group={next} me={me} status={statusOf(next)} />
        </section>}
        <section className="home-section" aria-labelledby="home-groups-title">
          <h2 id="home-groups-title">{next ? "Other groups" : "Your groups"}</h2>
          {others.length === 0 ? <p className="home-empty">{next ? "Nothing else planned yet." : "Plans you start or join show up here."}</p> : (
            <div className="list home-group-list">
              {others.map((g) => {
                const summary = groupSummary(g, me.timezone);
                const title = groupTitle(g, me.id);
                return <Link key={g.id} to={`/groups/${g.id}`} className="item home-group">
                  <GroupMark group={g} title={title} timeZone={me.timezone} />
                  <div className="grow home-group-details">
                    <div className="home-group-title">{title}</div>
                    <div className="home-group-plan">{g.state === "Blocked" ? summary.action || "No plan found" : summary.plan || g.domain_title}</div>
                    {g.state !== "Blocked" && summary.action && <div className="home-group-action">{summary.action}</div>}
                  </div>
                  <Status status={statusOf(g)} />
                  <span className="hide-sm"><Avatars names={g.members.map((m) => m.name)} /></span>
                  <span className="home-group-time hide-sm">{relativeTime(g.updated_at)}</span>
                </Link>;
              })}
            </div>
          )}
        </section>
      </div>
      {hasNeeds && <aside className="home-section home-needs" aria-labelledby="home-needs-title">
        <h2 id="home-needs-title">Needs you</h2>
        {actionError && <p role="alert" className="small text-bad">{actionError}</p>}
        {needs.length > 0 && <div className="list">{needs}</div>}
        {home.confirmations.map((c) => <ConfirmCard key={c.thread_id} item={c} domains={domains} onDone={reloadHome} />)}
      </aside>}
    </div>
  );
}
