import { Fragment, useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api.js";
import { noticeGroup, resultTarget, visibleChatEntry } from "../chat.js";
import { groupTitle } from "../conversation.js";
import { formatWhen } from "../format.js";
import { Icon } from "../icons.jsx";
import { useApp } from "../main.jsx";
import { completeStart, readStart } from "../start.js";
import { ConfirmCard, Link, OwnerQuestion, Status, ResearchSources } from "../ui.jsx";

const KIND = { event: "calendar", note: "file-text", rule: "list-checks", question: "message-square" };
const VERB = { created: "Added", updated: "Updated", deleted: "Deleted", set: "Saved", removed: "Removed", cancelled: "Cancelled", answered: "Answered" };
const WORKSPACE = [["calendar", "Calendar"], ["notes", "Notes"], ["rules", "Rules"]];

export function Result({ change, compact = false }) {
  const { me } = useApp();
  if (change.pending) return null;
  const target = resultTarget(change);
  const Component = target ? Link : "div";
  const saved = change.saved || change.action === "cancelled";
  return <Component {...(target ? { to: target } : {})} className={`chat-result ${saved ? "" : "failed"} ${compact ? "compact" : ""}`}>
    <span className="chat-result-icon"><Icon name={KIND[change.kind] ?? "check"} /></span>
    <span className="grow">
      <span className="chat-result-state">{saved ? VERB[change.action] ?? "Saved" : "Not saved"}</span>
      <span className="chat-result-title">{change.title || change.record?.summary || change.record?.title || "Change"}</span>
      {!compact && change.record?.start && <span className="chat-result-detail">
        {formatWhen(change.record.start, change.record.end, me.timezone)}{change.record.tentative ? " · Tentative" : ""}
      </span>}
      {!saved && change.error && <span className="chat-result-detail text-bad">{change.error}</span>}
    </span>
    {target && <Icon name="chevron-right" />}
  </Component>;
}

function Notice({ text }) {
  const { home, me } = useApp();
  const group = noticeGroup(text, home?.groups ?? []);
  const label = group ? text.replace(group.title, groupTitle(group, me.id)) : text;
  return group ? <Link to={`/groups/${group.id}`} className="chat-notice"><Icon name="message-square" />{label}<Icon name="chevron-right" /></Link>
    : <div className="chat-notice"><Icon name="list-checks" />{label}</div>;
}

function Message({ entry, me, optimistic = false }) {
  const own = entry.role === "owner";
  return <article className={`private-message ${own ? "outgoing" : "incoming"}`}>
    <div className="private-message-meta">
      <span>{own ? "You" : `${me.name}'s representative`}</span>
      {entry.at && <time dateTime={new Date(entry.at * 1000).toISOString()}>
        {new Date(entry.at * 1000).toLocaleTimeString("en-US", { timeZone: me.timezone, hour: "numeric", minute: "2-digit" })}
      </time>}
      {optimistic && <span>Sending</span>}
    </div>
    {entry.text && <div className="message-bubble"><p>{entry.text}</p></div>}
    <ResearchSources sources={entry.sources} timeZone={me.timezone} />
    {entry.changes?.map((change, i) => <Result key={i} change={change} />)}
    {entry.links?.map((link) => <Link key={link.group_id} to={`/groups/${encodeURIComponent(link.group_id)}`} className="chat-notice"><Icon name="message-square" />{link.status || link.title}<Icon name="chevron-right" /></Link>)}
    {entry.notices?.map((text, i) => <Notice key={i} text={text} />)}
  </article>;
}

export function ChatPage() {
  const { me, home, reloadHome, domains } = useApp();
  const [entries, setEntries] = useState([]);
  const [loaded, setLoaded] = useState(false);
  const draftKey = `private-chat-draft:${me.id}`;
  const pendingKey = `private-chat-pending:${me.id}`;
  const [text, setText] = useState(() => sessionStorage.getItem(draftKey) ?? "");
  const [sending, setSending] = useState(null);
  const [loadError, setLoadError] = useState("");
  const [sendError, setSendError] = useState("");
  const [atBottom, setAtBottom] = useState(true);
  const scroll = useRef(null);
  const composer = useRef(null);
  const follow = useRef(true);
  const loadSequence = useRef(0);
  const alive = useRef(true);
  const sendingNow = useRef(false);
  const startNow = useRef(false);
  const [starter] = useState(() => readStart(me.id, new URLSearchParams(window.location.search).get("start")));
  const [startAttempt, setStartAttempt] = useState(0);
  const pending = home?.confirmations ?? [];
  useEffect(() => { sessionStorage.setItem(draftKey, text); }, [draftKey, text]);
  const load = useCallback(async () => {
    const sequence = ++loadSequence.current;
    try {
      const data = await api("/api/chat");
      if (alive.current && sequence === loadSequence.current) {
        setEntries(data.entries ?? []);
        setLoaded(true);
        setLoadError("");
      }
      return data.entries ?? [];
    } catch {
      if (alive.current && sequence === loadSequence.current) setLoadError("Chat unavailable");
      return null;
    }
  }, []);
  useEffect(() => {
    alive.current = true;
    load();
    const timer = setInterval(() => { if (document.visibilityState === "visible") load(); }, 4000);
    return () => { alive.current = false; clearInterval(timer); };
  }, [load]);
  useEffect(() => {
    if (starter?.intent !== "check" || starter.completed || startNow.current) return;
    startNow.current = true;
    setSending({ role: "owner", text: "", start: entries.length });
    setSendError("");
    api("/api/chat/start", { method: "POST", body: {
      starter: "check", draft_id: starter.token, operation_id: starter.operation_id,
    } }).then(async () => {
      completeStart(me.id, starter.token);
      await load();
    }).catch((e) => setSendError(e.message || "Plans unavailable. Try again.")).finally(() => {
      setSending(null);
      startNow.current = false;
      reloadHome();
    });
  }, [starter, startAttempt]);
  useEffect(() => {
    if (follow.current && scroll.current) scroll.current.scrollTop = scroll.current.scrollHeight;
  }, [entries.length, sending, pending.length]);
  useEffect(() => {
    if (!composer.current) return;
    composer.current.style.height = "auto";
    composer.current.style.height = `${Math.min(composer.current.scrollHeight, 160)}px`;
  }, [text]);
  const send = async () => {
    const message = text.trim();
    if (!message || sendingNow.current || startNow.current) return;
    sendingNow.current = true;
    follow.current = true;
    setAtBottom(true);
    const start = entries.length;
    let operation;
    try { operation = JSON.parse(sessionStorage.getItem(pendingKey)); } catch { operation = null; }
    if (!operation || operation.message !== message) operation = { message, operation_id: crypto.randomUUID() };
    sessionStorage.setItem(pendingKey, JSON.stringify(operation));
    setText("");
    setSendError("");
    setSending({ role: "owner", text: message, at: Date.now() / 1000, start });
    try {
      await api("/api/chat", { method: "POST", body: operation });
      sessionStorage.removeItem(pendingKey);
      await load();
    } catch {
      const current = await load();
      if (current && !current.slice(start).some((e) => e.role === "owner" && e.text === message)) {
        setText((draft) => draft || message);
        setSendError("Message not sent. Try again.");
      } else {
        setSendError("Connection interrupted. Check the latest reply before sending again.");
      }
    } finally {
      setSending(null);
      sendingNow.current = false;
      reloadHome();
      composer.current?.focus();
    }
  };
  const optimistic = sending?.text && !entries.slice(sending.start).some((e) => e.role === "owner" && e.text === sending.text);
  const recent = entries.flatMap((e) => (e.changes ?? []).filter((c) => c.saved && !c.pending)).slice(-5).reverse();
  const visible = entries.filter(visibleChatEntry);
  const dayOf = (at) => new Date(at * 1000).toLocaleDateString("en-US", { timeZone: me.timezone, weekday: "short", month: "short", day: "numeric" });
  const latest = () => {
    follow.current = true;
    setAtBottom(true);
    if (scroll.current) scroll.current.scrollTop = scroll.current.scrollHeight;
  };
  return <div className="private-chat-workspace">
    <section className="private-chat-room" aria-label="Private chat">
      <header className="private-chat-header">
        <span className="private-chat-symbol"><Icon name="message-square" /></span>
        <div className="grow"><h1>{me.name}'s representative</h1><span className="private-chat-label"><Icon name="lock" />Private chat</span></div>
        {pending.length > 0 && <Status status={{ text: `${pending.length} to confirm`, tone: "warn" }} />}
      </header>
      {loadError && <div role="alert" className="private-chat-error"><span>{loadError}</span><button className="btn" onClick={load}>Reload</button></div>}
      <div className="private-thread" ref={scroll} onScroll={() => {
        const el = scroll.current;
        const bottom = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
        follow.current = bottom;
        setAtBottom(bottom);
      }}>
        {!loaded && !loadError && <Status status={{ text: "Loading", tone: "" }} />}
        {loaded && entries.length === 0 && !sending && <div className="private-chat-empty"><Icon name="message-square" /><h2>No messages</h2></div>}
        <div role="log" aria-label="Private conversation" aria-relevant="additions" className="private-messages">
          {visible.map((entry, i) => <Fragment key={`${entry.at}-${i}`}>
            {entry.at && (!i || dayOf(entry.at) !== dayOf(visible[i - 1].at)) && <div className="private-chat-day">{dayOf(entry.at)}</div>}
            <Message entry={entry} me={me} />
          </Fragment>)}
          {optimistic && <Message entry={sending} me={me} optimistic />}
          {sending && <div className="private-working" role="status"><Status status={{ text: "Working", tone: "" }} /></div>}
          {pending.map((item) => <ConfirmCard key={item.thread_id} item={item} domains={domains} onDone={() => { load(); reloadHome(); }} />)}
          {home?.questions?.map((question) => <OwnerQuestion key={question.id} question={question} onDone={() => { load(); reloadHome(); }} />)}
        </div>
      </div>
      {!atBottom && <div className="private-chat-latest"><button className="btn" onClick={latest}>Latest<Icon name="chevron-right" /></button></div>}
      {sendError && <div role="alert" className="private-chat-error"><span>{sendError}</span><button className="btn" onClick={() => {
        if (starter?.intent === "check" && !readStart(me.id, starter.token)?.completed) setStartAttempt((n) => n + 1);
        else load();
      }}>Retry</button></div>}
      <form className="private-composer" onSubmit={(e) => { e.preventDefault(); send(); }}>
        <textarea ref={composer} className="textarea" rows={1} maxLength={2000} placeholder="Message" aria-label="Message" value={text}
          onChange={(e) => setText(e.target.value)} onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); send(); }
          }} />
        {text.length > 1800 && <span className="small faint">{text.length}/2000</span>}
        <button className="btn primary icon-only lg" aria-label="Send" disabled={!text.trim() || Boolean(sending)}><Icon name="arrow-up" /></button>
      </form>
    </section>
    <aside className="private-chat-aside">
      <section className="private-chat-context"><h2>Your information</h2>
        {WORKSPACE.map(([path, label]) => <Link key={path} to={`/${path}`} className="private-workspace-link">
          <Icon name={KIND[path === "calendar" ? "event" : path === "notes" ? "note" : "rule"]} /><span>{label}</span><Icon name="chevron-right" />
        </Link>)}
      </section>
      {home?.groups?.length > 0 && <section className="private-chat-context"><h2>Your groups</h2>
        {home.groups.map((group) => <Link key={group.id} to={`/groups/${encodeURIComponent(group.id)}`} className="private-workspace-link"><Icon name="message-square" /><span>{groupTitle(group, me.id)}</span><Icon name="chevron-right" /></Link>)}
      </section>}
      {recent.length > 0 && <section className="private-chat-context"><h2>Recent results</h2>
        <div className="private-chat-results">{recent.map((change, i) => <Result key={i} change={change} compact />)}</div>
      </section>}
    </aside>
  </div>;
}
