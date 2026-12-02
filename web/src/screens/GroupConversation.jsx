import { useEffect, useRef, useState } from "react";
import { api } from "../api.js";
import { groupConversation, progressLabel } from "../conversation.js";
import { attachCalls, evaluationText, rejectedAnswers } from "../inspect.js";
import { Icon } from "../icons.jsx";
import { requestChanges } from "../intake.js";
import { InspectFold, InspectRows } from "../components/inspector.jsx";
import { Plan } from "../components/plans.jsx";
import { ResearchSources, WebSearchToggle } from "../components/research.jsx";
import { WorkingIndicator } from "../components/controls.jsx";
import { usePoll } from "../hooks.js";
import "./GroupConversation.css";

export function Speaker({ actor, viewer, colors, small = false }) {
  const own = actor.owner_id === viewer;
  const label = actor.role === "coordinator" ? "Coordinator"
    : actor.role === "representative" ? (own ? "Your representative" : `${actor.name}’s representative`) : actor.name;
  return <span className={`speaker ${actor.role}`} style={{ "--h": colors[actor.key] }}>
    {actor.role !== "coordinator" && <span className={`avatar ${small || actor.role === "representative" ? "sm" : ""}`} aria-hidden="true">
      {actor.name.slice(0, 1)}
    </span>}
    <span className="speaker-name">{label}</span>
    {own && actor.role === "person" && <span className="speaker-own">You</span>}
  </span>;
}

// A value kept in browser storage under `key`, read again when the key changes; storage failures fall back silently.
function useRemembered(store, key, fallback) {
  const read = () => { try { return store.getItem(key) ?? fallback; } catch { return fallback; } };
  const [state, setState] = useState({ key, value: read() });
  if (state.key !== key) setState({ key, value: read() });
  const set = (value) => {
    setState({ key, value });
    try { store.setItem(key, value); } catch { /* the choice just is not remembered */ }
  };
  return [state.value, set];
}

const VIEWS = [["messages", "Messages"], ["activity", "All activity"]];

export function Conversation({ data, me, colors, onReload, messagingAvailable, isOrganizer, working, ownerApp = false }) {
  const groupId = data.group.id;
  const [view, setView] = useRemembered(sessionStorage, `conversation-view:${me.id}:${groupId}`, "messages");
  const [intro] = useRemembered(localStorage, `group-intro:${me.id}:${groupId}`, "new");
  useEffect(() => {
    try { localStorage.setItem(`group-intro:${me.id}:${groupId}`, "seen"); } catch { /* shown again next time */ }
  }, [me.id, groupId]);
  const refused = usePoll(ownerApp ? "/api/refused" : null, 10);
  const entries = groupConversation(data, { refusals: refused.data?.refused, viewer: me.id, timeZone: me.timezone });
  const inspecting = me.inspect && view === "activity";
  const inspected = usePoll(inspecting ? `/api/groups/${encodeURIComponent(groupId)}/details` : null, 5);
  const calls = inspecting ? attachCalls(entries, inspected.data, me.id) : { byEntry: {}, waiting: [] };
  const step = progressLabel(data, me.id);
  const [pending, setPending] = useState(null);
  const scroll = useRef(null);
  const follow = useRef(true);
  const last = entries.at(-1)?.id;
  useEffect(() => {
    if (pending?.waiting) follow.current = true;
    if (!follow.current || !scroll.current) return;
    if (getComputedStyle(scroll.current).overflowY === "visible") {
      scroll.current.querySelector("li:last-child")?.scrollIntoView({ block: "end" });
    } else scroll.current.scrollTop = scroll.current.scrollHeight;
  }, [last, pending]);
  const fields = data.group.proposal_fields;
  return <section className="conversation-panel" aria-label="Coordination conversation">
    <div className="conversation-heading">
      <h2>Conversation</h2><span className="muted">{data.group.members.length} people</span>
      <div className="segmented" role="group" aria-label="Conversation view">
        {VIEWS.map(([id, label]) => <button key={id} type="button" aria-pressed={view === id} onClick={() => setView(id)}>{label}</button>)}
      </div>
    </div>
    <div className="conversation-scroll" ref={scroll} onScroll={() => {
      const el = scroll.current;
      follow.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
    }}>
      <ol className="conversation-entries" role="log" aria-label="Group conversation" aria-relevant="additions">
        {ownerApp && intro === "new" && <li className="conversation-entry representative outgoing" style={{ "--message-hue": colors[`representative:${me.id}`] }}>
          <div className="conversation-meta">
            <Speaker actor={{ role: "representative", name: me.name, owner_id: me.id, key: `representative:${me.id}` }} viewer={me.id} colors={colors} />
          </div>
          <div className="conversation-body"><div className="message-bubble">
            <p>I'll tell you if a plan clashes with your calendar or rules.</p>
          </div></div>
        </li>}
        {entries.map((entry) => <li key={entry.id}
          className={`conversation-entry ${entry.actor.role} ${entry.actor.owner_id === me.id ? "outgoing" : "incoming"} ${entry.guardrail ? "guardrail" : ""}`}
          style={{ "--message-hue": colors[entry.actor.key] }} data-entry-id={entry.id}>
          <div className="conversation-meta">
            <Speaker actor={entry.actor} viewer={me.id} colors={colors} />
            <time dateTime={entry.at} title={new Date(entry.at).toLocaleString("en-US", { timeZone: me.timezone })}>
              {new Date(entry.at).toLocaleTimeString("en-US", { timeZone: me.timezone, hour: "numeric", minute: "2-digit" })}
            </time>
          </div>
          <div className="conversation-body">
            <div className="message-bubble">
              <p>{entry.guardrail && <Icon name="lock" />}{entry.text}</p>
              {entry.proposal && <div className="conversation-proposal">
                <Plan fields={fields} terms={entry.proposal.terms}
                  previous={data.proposals.find((p) => p.id === entry.proposal.predecessor_id)?.terms} timeZone={me.timezone} />
                {entry.proposal.note && <p className="proposal-note">{entry.proposal.note}</p>}
              </div>}
            </div>
            <ResearchSources sources={entry.sources} timeZone={me.timezone} />
            {entry.requestDraft && <RequestDraft draft={entry.requestDraft} group={data.group} me={me} onReload={onReload} canApply={isOrganizer && !["Agreed", "Closed"].includes(data.group.state)} />}
            {view === "activity" && entry.exchange && <p className="exchange">{entry.exchange}</p>}
            {inspecting && (entry.exchange || calls.byEntry[entry.id]) && <InspectFold>
              <InspectEntry entry={entry} calls={calls.byEntry[entry.id]} />
            </InspectFold>}
          </div>
        </li>)}
        {pending && !(data.conversation ?? []).some(entry => entry.operation_id === pending.operation_id && entry.role === "owner") &&
          <li className="conversation-entry person outgoing" data-pending-message="true"
            style={{ "--message-hue": colors[`person:${me.id}`] }}>
            <div className="conversation-meta"><Speaker actor={{ role: "person", name: me.name, owner_id: me.id, key: `person:${me.id}` }} viewer={me.id} colors={colors} />
              <span className="small muted">{pending.waiting ? "Sending" : "Reply unavailable"}</span></div>
            <div className="conversation-body"><div className="message-bubble"><p>{pending.message}</p></div></div>
          </li>}
        {calls.waiting.length > 0 && <li className="conversation-entry coordinator incoming">
          <div className="conversation-body"><InspectFold><InspectRows steps={calls.waiting} /></InspectFold></div>
        </li>}
      </ol>
    </div>
    {!messagingAvailable && working && <WorkingIndicator label={step ?? undefined} />}
    {messagingAvailable && <GroupComposer group={data.group} entries={data.conversation ?? []} me={me} onReload={onReload} working={working} step={step} onPending={setPending} />}
  </section>;
}

function InspectEntry({ entry, calls = [] }) {
  const steps = [...calls, ...rejectedAnswers(entry.details?.deliveries)];
  const { fields, text } = evaluationText(entry.details);
  return <>
    {steps.length > 0 && <InspectRows steps={steps} />}
    {entry.exchange && <><div className="small muted">A2A message</div><pre>{JSON.stringify(fields, null, 2)}</pre>
      {text && <><div className="small muted">Reply text</div><pre>{text}</pre></>}</>}
  </>;
}

function GroupSearchToggle({ group, me, onReload, onError }) {
  const [busy, setBusy] = useState(false);
  const organizer = group.members.find((m) => m.role === "organizer");
  const mine = organizer.owner_id === me.id;
  const on = Boolean(group.request.web_search);
  const change = async (enabled) => {
    setBusy(true); onError("");
    try { await api(`/api/groups/${group.id}/web-search`, { method: "POST", body: { enabled } }); await onReload(); }
    catch (err) { onError(err.message); }
    finally { setBusy(false); }
  };
  const closed = group.state === "Closed" || (group.state === "Agreed" && !on);
  return <WebSearchToggle on={on} onChange={change} disabled={!mine || busy || closed}
    hint={mine ? undefined : `Web search is ${on ? "on" : "off"}. Only ${organizer.name} can change it.`} />;
}

function GroupComposer({ group, entries, me, onReload, working, step, onPending }) {
  const draftKey = `shared-chat-draft:${me.id}:${group.id}`;
  const pendingKey = `shared-chat-pending:${me.id}:${group.id}`;
  const [text, setText] = useState(() => sessionStorage.getItem(draftKey) ?? "");
  const [operation, setOperation] = useState(() => {
    try { return JSON.parse(sessionStorage.getItem(pendingKey)); } catch { return null; }
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const active = useRef(null);
  const controller = useRef(null);
  useEffect(() => { sessionStorage.setItem(draftKey, text); }, [draftKey, text]);
  useEffect(() => { onPending(operation ? { ...operation, waiting: busy } : null); }, [operation, busy, onPending]);
  useEffect(() => () => controller.current?.abort(), []);
  useEffect(() => {
    if (!operation || !entries.some(entry => entry.operation_id === operation.operation_id && entry.role === "coordinator")) return;
    active.current = null;
    controller.current?.abort();
    sessionStorage.removeItem(pendingKey);
    setOperation(null); setBusy(false); setError("");
  }, [entries, operation, pendingKey]);
  const send = async (retry = null) => {
    const message = retry?.message ?? text.trim();
    if (!message || active.current || (operation && !retry)) return;
    const next = retry ?? { message, operation_id: crypto.randomUUID(), at: Date.now() / 1000 };
    active.current = next.operation_id;
    setBusy(true); setError("");
    if (!retry) setText("");
    const abort = new AbortController();
    controller.current = abort;
    try {
      sessionStorage.setItem(pendingKey, JSON.stringify(next));
      setOperation(next);
      await api(`/api/groups/${group.id}/messages`, { method: "POST", body: {
        message: next.message, operation_id: next.operation_id,
      }, signal: abort.signal, timeoutMs: 60000 });
      if (active.current !== next.operation_id) return;
      sessionStorage.removeItem(pendingKey);
      setOperation(null);
      onReload();
    } catch (err) {
      if (active.current !== next.operation_id) return;
      setError(err.message || "Lost the connection. Check for a reply, or retry this message.");
      if ([400, 403, 404, 409, 422].includes(err.status)) {
        sessionStorage.removeItem(pendingKey);
        setOperation(null); setText(current => current || message);
      }
      onReload();
    } finally {
      if (active.current === next.operation_id) { active.current = null; setBusy(false); }
    }
  };
  return <div className="group-composer-wrap">
    {error && <p className="small text-bad" role="alert">{error}</p>}
    {operation && !busy && <div className="chat-retry"><span className="small muted">Check for a reply, or retry this message.</span>
      <button className="btn" onClick={() => send(operation)}>Retry message</button></div>}
    <form className="group-composer" onSubmit={(e) => { e.preventDefault(); send(); }}>
      <textarea className="textarea" rows={1} aria-label="Message group" placeholder="Message group" maxLength={2000} value={text} disabled={group.state === "Closed"}
        onChange={(e) => setText(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); send(); } }} />
      <GroupSearchToggle group={group} me={me} onReload={onReload} onError={setError} />
      <button className="btn primary icon-only lg" aria-label="Send to group" disabled={!text.trim() || busy || Boolean(operation) || group.state === "Closed"}><Icon name="arrow-up" /></button>
    </form>
    {(busy || working) && <WorkingIndicator label={busy ? "Reading your message" : step ?? undefined} />}
  </div>;
}

export function ApplyRequest({ draft, group, onReload }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const apply = async () => {
    setBusy(true); setError("");
    try { await api(`/api/groups/${group.id}/request-drafts/${draft.id}/apply`, { method: "POST", body: {} }); await onReload(); }
    catch (err) { setError(err.message); }
    finally { setBusy(false); }
  };
  return <>
    <button className="btn primary" disabled={busy} onClick={apply}>Apply request</button>
    {error && <p className="small text-bad" role="alert">{error}</p>}
  </>;
}

function RequestDraft({ draft, group, me, onReload, canApply }) {
  const current = group.open_suggestion?.id === draft.id;
  const organizer = group.members.find((m) => m.role === "organizer");
  return <section className="request-draft card card-pad stack" aria-label="Suggested request change">
    <h2>{current ? "Suggested request" : "Previous suggestion"}</h2>
    <dl className="plan">{requestChanges(group, draft.request, me.timezone).map((row) => <div key={row.key} style={{ display: "contents" }}><dt>{row.label}</dt><dd>
      {row.before && <del className="small muted" style={{ display: "block" }}>{row.before}</del>}{row.value}
    </dd></div>)}
    </dl>
    <ResearchSources sources={draft.request.research?.sources} timeZone={me.timezone} />
    {current && (canApply ? <ApplyRequest draft={draft} group={group} onReload={onReload} />
      : organizer.owner_id !== me.id && <p className="small muted">Waiting for {organizer.name} to apply this change.</p>)}
  </section>;
}
