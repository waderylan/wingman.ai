import { Fragment, useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api.js";
import { noticeGroup, resultTarget, visibleChatEntry } from "../chat.js";
import { groupTitle } from "../conversation.js";
import { formatWhen } from "../format.js";
import { Icon } from "../icons.jsx";
import { useApp } from "../context.js";
import { isConnected } from "../nav.js";
import { completeStart, readStart } from "../start.js";
import { repeatNote } from "../setup.js";
import { chatSuggestions } from "../suggest.js";
import { ConfirmCard, OwnerQuestion } from "../components/decisions.jsx";
import { Link } from "../navigation.jsx";
import { Status, WorkingIndicator } from "../components/controls.jsx";
import { ResearchSources, WebSearchToggle } from "../components/research.jsx";
import { TurnDetails } from "../components/inspector.jsx";
import { useStartContext } from "../hooks.js";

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
    <Icon name={KIND[change.kind] ?? "check"} className="icon chat-result-icon" />
    <span className="grow">
      <span className="chat-result-state">{saved ? VERB[change.action] ?? "Saved" : "Not saved"}</span>
      <span className="chat-result-title">{change.title || change.record?.summary || change.record?.title || "Change"}</span>
      {!compact && change.record?.start && <span className="chat-result-detail">
        {formatWhen(change.record.start, change.record.end, me.timezone)}{change.record.tentative ? ", tentative" : ""}
      </span>}
      {!compact && change.record?.repeat && <span className="chat-result-detail">{repeatNote(change.record.repeat)}</span>}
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
  const agent = isConnected(me) ? me.representative.name : "Your representative";
  return <article className={`private-message ${own ? "outgoing" : "incoming"}`}>
    <div className="private-message-meta">
      <span>{own ? "You" : agent}</span>
      {entry.at && <time dateTime={new Date(entry.at * 1000).toISOString()}>
        {new Date(entry.at * 1000).toLocaleTimeString("en-US", { timeZone: me.timezone, hour: "numeric", minute: "2-digit" })}
      </time>}
      {optimistic && <span>{entry.waiting === false ? "Reply unavailable" : "Sending"}</span>}
    </div>
    {entry.text && <div className="message-bubble"><p>{entry.text}</p></div>}
    <ResearchSources sources={entry.sources} timeZone={me.timezone} />
    {entry.changes?.map((change, i) => <Result key={i} change={change} />)}
    {entry.links?.map((link) => <Link key={link.group_id} to={`/groups/${encodeURIComponent(link.group_id)}`} className="chat-notice"><Icon name="message-square" />{link.status || link.title}<Icon name="chevron-right" /></Link>)}
    {entry.notices?.map((text, i) => <Notice key={i} text={text} />)}
    {me.inspect && !own && !optimistic && <TurnDetails operationId={entry.operation_id} />}
  </article>;
}

function Introduction() {
  return <article className="private-message incoming private-intro">
    <div className="private-message-meta"><span>Your representative</span></div>
    <div className="message-bubble"><p>
      Ask me about your <Link to="/calendar">calendar</Link>, <Link to="/notes">notes</Link> and <Link to="/rules">rules</Link>, or have me change them.
    </p></div>
  </article>;
}

export function ChatPage() {
  const { me, home, reloadHome, domains } = useApp();
  const connected = isConnected(me);
  const [entries, setEntries] = useState([]);
  const [loaded, setLoaded] = useState(false);
  const draftKey = `private-chat-draft:${me.id}`;
  const pendingKey = `private-chat-pending:${me.id}`;
  const [text, setText] = useState(() => sessionStorage.getItem(draftKey) ?? "");
  const [sending, setSending] = useState(() => {
    try {
      const operation = JSON.parse(sessionStorage.getItem(pendingKey));
      return operation ? { ...operation, role: "owner", text: operation.message, waiting: false } : null;
    } catch { return null; }
  });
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
  const activeOperation = useRef(null);
  const controller = useRef(null);
  const [starter] = useState(() => connected ? null : readStart(me.id, new URLSearchParams(window.location.search).get("start")));
  const [startAttempt, setStartAttempt] = useState(0);
  const pending = home?.confirmations ?? [];
  const context = useStartContext(me.id, !connected);
  const searchKey = `private-chat-search:${me.id}`;
  const [webSearch, setWebSearch] = useState(() => sessionStorage.getItem(searchKey) === "on");
  useEffect(() => { sessionStorage.setItem(searchKey, webSearch ? "on" : "off"); }, [searchKey, webSearch]);
  const quick = chatSuggestions({ events: context.events, me });
  useEffect(() => { sessionStorage.setItem(draftKey, text); }, [draftKey, text]);
  const load = useCallback(async () => {
    const sequence = ++loadSequence.current;
    try {
      const data = await api("/api/chat", { timeoutMs: 15000 });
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
    return () => { alive.current = false; clearInterval(timer); controller.current?.abort(); };
  }, [load]);
  useEffect(() => {
    if (!sending?.operation_id || !entries.some(entry => entry.role === "representative" && entry.operation_id === sending.operation_id)) return;
    activeOperation.current = null;
    controller.current?.abort();
    sendingNow.current = false; startNow.current = false;
    sessionStorage.removeItem(pendingKey);
    if (starter?.operation_id === sending.operation_id) completeStart(me.id, starter.token);
    setSending(null); setSendError("");
  }, [entries, sending, pendingKey, starter]);
  useEffect(() => {
    if (starter?.intent !== "check" || starter.completed || startNow.current) return;
    startNow.current = true;
    activeOperation.current = starter.operation_id;
    const abort = new AbortController();
    controller.current = abort;
    setSending({ role: "owner", text: "", operation_id: starter.operation_id, waiting: true });
    setSendError("");
    api("/api/chat/start", { method: "POST", body: {
      starter: "check", draft_id: starter.token, operation_id: starter.operation_id,
    }, signal: abort.signal, timeoutMs: 60000 }).then(async () => {
      if (activeOperation.current !== starter.operation_id) return;
      completeStart(me.id, starter.token);
      await load();
    }).catch((e) => {
      if (activeOperation.current === starter.operation_id) setSendError(e.message || "Plans unavailable. Try again.");
    }).finally(() => {
      if (activeOperation.current !== starter.operation_id) return;
      activeOperation.current = null; startNow.current = false;
      setSending(current => current ? { ...current, waiting: false } : null);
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
  const send = async (retry = null, typed = text) => {
    const message = retry?.message ?? typed.trim();
    if (!message || sendingNow.current || startNow.current || (sending && !retry)) return;
    sendingNow.current = true;
    follow.current = true;
    setAtBottom(true);
    const operation = retry ?? { message, operation_id: crypto.randomUUID(), at: Date.now() / 1000, web_search: webSearch };
    sessionStorage.setItem(pendingKey, JSON.stringify(operation));
    activeOperation.current = operation.operation_id;
    const abort = new AbortController();
    controller.current = abort;
    if (!retry) setText("");
    setSendError("");
    setSending({ ...operation, role: "owner", text: message, waiting: true });
    try {
      await api("/api/chat", { method: "POST", body: { message, operation_id: operation.operation_id,
        ...(connected ? {} : { web_search: Boolean(operation.web_search) }) }, signal: abort.signal, timeoutMs: connected ? 130000 : 60000 });
      if (activeOperation.current !== operation.operation_id) return;
      sessionStorage.removeItem(pendingKey);
      await load();
    } catch (error) {
      if (activeOperation.current !== operation.operation_id) return;
      await load();
      if (activeOperation.current !== operation.operation_id) return;
      if ([400, 403, 404, 409, 422].includes(error.status)) {
        sessionStorage.removeItem(pendingKey); setSending(null);
        setText((draft) => draft || message);
        setSendError(error.message || "Message not sent. Try again.");
      } else {
        setSendError(error.message || "Lost the connection. Check for a reply, or retry this message.");
      }
    } finally {
      if (activeOperation.current !== operation.operation_id) return;
      activeOperation.current = null;
      setSending(current => current ? { ...current, waiting: false } : null);
      sendingNow.current = false;
      reloadHome();
      composer.current?.focus();
    }
  };
  const optimistic = sending?.text && !entries.some((e) => e.role === "owner" && e.operation_id === sending.operation_id);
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
        <div className="grow"><h1>Chat</h1>{!connected && <span className="private-chat-label"><Icon name="lock" />Only you see this conversation</span>}</div>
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
        {loaded && entries.length === 0 && !sending && !connected && <div className="private-chat-empty">
          <h2>Ask about your week, or have something added to it.</h2>
          <Introduction />
          <div className="private-chat-ideas">{quick.map((question, i) => <button key={question} type="button" className={`private-chat-idea g${(i * 2 + 1) % 6}`} onClick={() => send(null, question)}>
            <span>{question}</span><Icon name="arrow-up" />
          </button>)}</div>
        </div>}
        <div role="log" aria-label="Private conversation" aria-relevant="additions" className="private-messages">
          {!connected && (entries.length > 0 || sending) && <Introduction />}
          {visible.map((entry, i) => <Fragment key={`${entry.at}-${i}`}>
            {entry.at && (!i || dayOf(entry.at) !== dayOf(visible[i - 1].at)) && <div className="private-chat-day">{dayOf(entry.at)}</div>}
            <Message entry={entry} me={me} />
          </Fragment>)}
          {optimistic && <Message entry={sending} me={me} optimistic />}
          {sending?.waiting && <WorkingIndicator poll={`/api/progress/${sending.operation_id}`} />}
          {pending.map((item) => <ConfirmCard key={item.thread_id} item={item} domains={domains} onDone={() => { load(); reloadHome(); }} />)}
          {home?.questions?.map((question) => <OwnerQuestion key={question.id} question={question} onDone={() => { load(); reloadHome(); }} />)}
        </div>
      </div>
      {!atBottom && <div className="private-chat-latest"><button className="btn" onClick={latest}>Latest<Icon name="chevron-right" /></button></div>}
      {(sendError || sending && !sending.waiting) && <div role="alert" className="private-chat-error"><span>{sendError || "Check for a reply, or retry this message."}</span><button className="btn" onClick={() => {
        if (starter?.intent === "check" && !readStart(me.id, starter.token)?.completed) setStartAttempt((n) => n + 1);
        else if (sending && !sending.waiting) send(sending);
        else load();
      }}>Retry</button></div>}
      {!connected && entries.length > 0 && !text && !sending && <div className="private-chat-quick" role="group" aria-label="Quick questions">
        {quick.map((question) => <button key={question} type="button" className="chip" onClick={() => send(null, question)}>{question}</button>)}
      </div>}
      <form className="private-composer" onSubmit={(e) => { e.preventDefault(); send(); }}>
        <textarea ref={composer} className="textarea" rows={1} maxLength={2000} placeholder="Ask anything…" aria-label="Message" value={text}
          onChange={(e) => setText(e.target.value)} onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); send(); }
          }} />
        {text.length > 1800 && <span className="small faint">{text.length}/2000</span>}
        {!connected && <WebSearchToggle on={webSearch} onChange={setWebSearch} />}
        <button className="btn primary icon-only lg" aria-label="Send" disabled={!text.trim() || Boolean(sending)}><Icon name="arrow-up" /></button>
      </form>
    </section>
    <aside className="private-chat-aside">
      {!connected && <section className="private-chat-context"><h2>Open</h2>
        {WORKSPACE.map(([path, label]) => <Link key={path} to={`/${path}`} className="private-workspace-link">
          <Icon name={KIND[path === "calendar" ? "event" : path === "notes" ? "note" : "rule"]} /><span>{label}</span><Icon name="chevron-right" />
        </Link>)}
      </section>}
      {home?.groups?.length > 0 && <section className="private-chat-context"><h2>Your groups</h2>
        {home.groups.map((group) => <Link key={group.id} to={`/groups/${encodeURIComponent(group.id)}`} className="private-workspace-link"><Icon name="message-square" /><span title={groupTitle(group, me.id)}>{groupTitle(group, me.id)}</span><Icon name="chevron-right" /></Link>)}
      </section>}
      {recent.length > 0 && <section className="private-chat-context"><h2>Recent results</h2>
        <div className="private-chat-results">{recent.map((change, i) => <Result key={i} change={change} compact />)}</div>
      </section>}
    </aside>
  </div>;
}
