import { useEffect, useRef, useState } from "react";
import { api } from "../api.js";
import { formatWhen, groupStatus, groupTone, reasonText, windowOf } from "../format.js";
import { groupConversation, groupTitle, joinNames, speakerColors, waitingText } from "../conversation.js";
import { Icon } from "../icons.jsx";
import { requestChanges, requestRows } from "../intake.js";
import { Avatars, InvitePlan, Link, Menu, OwnerQuestion, Plan, Status, Switch, navigate, ResearchSources, WorkingIndicator } from "../ui.jsx";

function memberLine(member, group, proposal, fields) {
  if (!member.joined) return { text: group.state === "Blocked" ? "Not joined" : "Joining", tone: "muted" };
  if (!proposal) return { text: "", tone: "muted" };
  const decision = proposal.decisions.find((d) => d.name === member.name);
  const evaluation = proposal.evaluations.filter((e) => e.name === member.name && !e.late)
    .sort((a, b) => (a.purpose === "recheck") - (b.purpose === "recheck")).pop();
  const delivery = proposal.deliveries.find((d) => d.name === member.name && d.status !== "done");
  if (group.state === "Agreed") return { text: "Approved", tone: "text-ok" };
  if (evaluation?.verdict === "objection") {
    return { text: evaluation.reasons.filter((r) => r.category !== "soft_preference").map((r) => reasonText(r, fields)).join(", ") || "Doesn't work", tone: "text-bad" };
  }
  if (decision) return { text: decision.decision === "approve" ? "Approved" : "Declined", tone: decision.decision === "approve" ? "text-ok" : "text-bad" };
  if (delivery && (delivery.attempts > 0 || delivery.status === "failed")) return { text: "Couldn't check", tone: "text-bad" };
  if (!evaluation) return { text: group.state === "Evaluating" ? "Checking" : "", tone: "muted" };
  if (evaluation.verdict === "unknown") return { text: "Couldn't confirm", tone: "muted" };
  if (evaluation.verdict === "owner_input_required") return { text: "Reviewing", tone: "muted" };
  const soft = evaluation.reasons.map((r) => reasonText(r, fields)).join(", ");
  if (group.state === "AwaitingOwners") return { text: soft ? `Hasn't approved yet. ${soft}` : "Hasn't approved yet", tone: "muted" };
  return { text: soft || "Works", tone: "muted" };
}

function SharingPanel({ group, me, onDone }) {
  const mine = group.members.find((m) => m.owner_id === me.id);
  const [ops, setOps] = useState(new Set(mine?.shares ?? []));
  const toggle = (op) => setOps((s) => { const n = new Set(s); n.has(op) ? n.delete(op) : n.add(op); return n; });
  const options = [["reason_categories", "Reasons"], ["availability", "Busy times"],
    ...group.proposal_fields.filter((f) => f.type !== "datetime").map((f) => [`limit:${f.name}`, `Limit on ${f.label.toLowerCase()}`])];
  const save = async () => {
    await api(`/api/groups/${group.id}/sharing`, { method: "PUT", body: { operations: ["verdict", ...ops] } });
    onDone();
  };
  return (
    <div className="card card-pad stack" style={{ gap: 4 }}>
      <h2 style={{ marginBottom: 6 }}>Sharing</h2>
      {options.map(([op, label]) => (
        <div key={op} className="toggle-row"><span className="grow">{label}</span><Switch label={label} checked={ops.has(op)} onChange={() => toggle(op)} /></div>
      ))}
      <div className="row" style={{ justifyContent: "flex-end", marginTop: 8 }}>
        <button className="btn" onClick={onDone}>Cancel</button>
        <button className="btn primary" onClick={save}>Save</button>
      </div>
    </div>
  );
}

function Speaker({ actor, viewer, colors, small = false }) {
  const own = actor.owner_id === viewer;
  const label = actor.role === "coordinator" ? "Coordinator"
    : actor.role === "representative" ? `${actor.name}’s representative` : actor.name;
  return <span className={`speaker ${actor.role}`} style={{ "--h": colors[actor.key] }}>
    {actor.role !== "coordinator" && <span className={`avatar ${small || actor.role === "representative" ? "sm" : ""}`} aria-hidden="true">
      {actor.name.slice(0, 1)}
    </span>}
    <span className="speaker-name">{label}</span>
    {own && actor.role === "person" && <span className="speaker-own">You</span>}
  </span>;
}

function Conversation({ data, me, colors, onReload, messagingAvailable, isOrganizer, working }) {
  const entries = groupConversation(data);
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
    <div className="conversation-heading"><h2>Conversation</h2><span className="muted">{data.group.members.length} people</span></div>
    <div className="conversation-scroll" ref={scroll} onScroll={() => {
      const el = scroll.current;
      follow.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
    }}>
      <ol className="conversation-entries" role="log" aria-label="Group conversation" aria-relevant="additions">
        {entries.map((entry) => <li key={entry.id}
          className={`conversation-entry ${entry.actor.role} ${entry.actor.owner_id === me.id ? "outgoing" : "incoming"}`}
          style={{ "--message-hue": colors[entry.actor.key] }} data-entry-id={entry.id}>
          <div className="conversation-meta">
            <Speaker actor={entry.actor} viewer={me.id} colors={colors} />
            <time dateTime={entry.at} title={new Date(entry.at).toLocaleString("en-US", { timeZone: me.timezone })}>
              {new Date(entry.at).toLocaleTimeString("en-US", { timeZone: me.timezone, hour: "numeric", minute: "2-digit" })}
            </time>
          </div>
          <div className="conversation-body">
            <div className="message-bubble">
              <p>{entry.text}</p>
              {entry.proposal && <div className="conversation-proposal">
                <Plan fields={fields} terms={entry.proposal.terms}
                  previous={data.proposals.find((p) => p.id === entry.proposal.predecessor_id)?.terms} timeZone={me.timezone} />
                {entry.proposal.note && <p className="proposal-note">{entry.proposal.note}</p>}
              </div>}
            </div>
            <ResearchSources sources={entry.sources} timeZone={me.timezone} />
            {entry.requestDraft && <RequestDraft draft={entry.requestDraft} group={data.group} me={me} onReload={onReload} canApply={isOrganizer && !["Agreed", "Closed"].includes(data.group.state)} />}
            {entry.details && <details className="fold message-details">
              <summary><Icon name="chevron-right" />{entry.repeatCount ? `${entry.repeatCount} updates` : "Details"}</summary>
              {entry.technicalLabel && <div className="small muted">{entry.technicalLabel}</div>}
              <pre>{JSON.stringify(entry.details, null, 2)}</pre>
            </details>}
          </div>
        </li>)}
        {pending && !(data.conversation ?? []).some(entry => entry.operation_id === pending.operation_id && entry.role === "owner") &&
          <li className="conversation-entry person outgoing" data-pending-message="true"
            style={{ "--message-hue": colors[`person:${me.id}`] }}>
            <div className="conversation-meta"><Speaker actor={{ role: "person", name: me.name, owner_id: me.id, key: `person:${me.id}` }} viewer={me.id} colors={colors} />
              <span className="small muted">{pending.waiting ? "Sending" : "Reply unavailable"}</span></div>
            <div className="conversation-body"><div className="message-bubble"><p>{pending.message}</p></div></div>
          </li>}
      </ol>
    </div>
    {!messagingAvailable && working && <WorkingIndicator />}
    {messagingAvailable && <GroupComposer group={data.group} entries={data.conversation ?? []} me={me} onReload={onReload} working={working} onPending={setPending} />}
  </section>;
}

function GroupComposer({ group, entries, me, onReload, working, onPending }) {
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
      setError(err.message || "Connection interrupted. Check for a reply, or retry this message.");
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
      <button className="btn primary icon-only lg" aria-label="Send to group" disabled={!text.trim() || busy || Boolean(operation) || group.state === "Closed"}><Icon name="arrow-up" /></button>
    </form>
    {(busy || working) && <WorkingIndicator />}
  </div>;
}

function RequestDraft({ draft, group, me, onReload, canApply }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const current = group.request_revision === draft.request_revision && group.research_revision === draft.research_revision;
  const apply = async () => {
    setBusy(true); setError("");
    try { await api(`/api/groups/${group.id}/request-drafts/${draft.id}/apply`, { method: "POST", body: {} }); await onReload(); }
    catch (err) { setError(err.message); }
    finally { setBusy(false); }
  };
  return <section className="request-draft card card-pad stack" aria-label="Suggested request change">
    <h2>{current ? "Suggested request" : "Previous suggestion"}</h2>
    <dl className="plan">{requestChanges(group, draft.request, me.timezone).map((row) => <div key={row.key} style={{ display: "contents" }}><dt>{row.label}</dt><dd>
      {row.before && <del className="small muted" style={{ display: "block" }}>{row.before}</del>}{row.value}
    </dd></div>)}
    </dl>
    <ResearchSources sources={draft.request.research?.sources} timeZone={me.timezone} />
    {canApply && current && <button className="btn primary" disabled={busy} onClick={apply}>Apply request</button>}
    {error && <p className="small text-bad" role="alert">{error}</p>}
  </section>;
}

function PrivateEvidence({ evidence: data, group, timeZone }) {
  if (!data) return null;
  const verdict = { acceptable: "No objections", objection: "Does not work", unknown: "Could not confirm", owner_input_required: "Your review needed" }[data.verdict];
  return <details className="private-evidence card">
    <summary><Icon name="lock" /><span className="grow">Your check</span><Icon name="chevron-right" /></summary>
    <div className="private-evidence-body stack">
      {(data.context_changed || data.status === "stale") && <span className="small muted">Out of date</span>}
      {data.current_input_changes?.map((change, i) => {
        const source = change.after ?? change.before;
        const Component = change.after ? "a" : "div";
        return <Component key={`input:${change.kind}:${change.id}:${i}`} href={change.after?.href} className="evidence-source">
          <Icon name={source.kind === "calendar" ? "calendar" : source.kind === "note" ? "file-text" : "list-checks"} />
          <span className="grow"><strong>{source.title}</strong><span className="small muted">{change.after ? change.before ? "Changed since this check" : "Added since this check" : "Removed since this check"}</span></span>
          {change.after && <Icon name="chevron-right" />}
        </Component>;
      })}
      {verdict && <strong>{verdict}</strong>}
      {data.reasons?.length > 0 && <p>{data.reasons.map((reason) => typeof reason === "string" ? reason : reasonText(reason, group.proposal_fields)).join(", ")}</p>}
      {data.sources?.map((source, i) => <a key={`${source.kind}:${source.id}:${i}`} href={source.href} className="evidence-source">
        <Icon name={source.kind === "calendar" ? "calendar" : source.kind === "note" ? "file-text" : "list-checks"} /><span className="grow"><strong>{source.title}</strong>{!source.quote && <span className="small muted">{source.kind === "calendar" && source.start ? formatWhen(source.start, source.end, timeZone) : source.description}</span>}{source.quote && <q>{source.quote}</q>}</span>{source.href && <Icon name="chevron-right" />}
      </a>)}
      {data.changes?.length > 0 && <div className="evidence-changes">{data.changes.map((change, i) => <div key={`${change.kind}:${change.id}:${i}`} className="evidence-change">
        <span className="small muted">{change.after ? change.before ? "Changed" : "Added" : "Removed"}</span>
        {change.before && <del>{change.before.title}{change.before.description ? `: ${change.before.description}` : ""}</del>}
        {change.after && <a href={change.after.href}>{change.after.title}{change.after.description ? `: ${change.after.description}` : ""}</a>}
      </div>)}</div>}
    </div>
  </details>;
}

export function GroupView({ data, me, home, busy, error, onAction, onReload, sharingAvailable = true, messagingAvailable = true }) {
  const [sharing, setSharing] = useState(false);
  const { group, proposals } = data;
  const fields = group.proposal_fields;
  const current = proposals.find((p) => p.id === group.current_proposal_id);
  const [startField] = windowOf(fields) ?? [];
  const calendarDate = startField && current?.terms[startField.name];
  const previous = current && proposals.find((p) => p.id === current.predecessor_id);
  const isOrganizer = group.members.find((m) => m.role === "organizer")?.owner_id === me.id;
  const left = group.members.find((m) => m.owner_id === me.id)?.withdrawn;
  const mine = data.my_decision;
  const myTurn = !left && mine?.waiting && group.state === "AwaitingOwners" && !group.rechecking && !data.owner_questions?.length;
  const reopen = home?.reopen?.find((r) => r.group_id === group.id);
  const evaluated = current ? new Set(current.evaluations.filter((e) => !e.late && e.purpose === "evaluate").map((e) => e.name)).size : 0;
  const decided = current ? current.decisions.length : 0;
  const status = groupStatus({ ...group, checked: evaluated, waitingOn: group.members.length - decided }, { waiting: myTurn });
  const working = ["Gathering", "Revising", "Evaluating"].includes(group.state)
    || (group.state === "AwaitingOwners" && group.rechecking);
  const colors = speakerColors(group.members);
  const waiting = waitingText(group, current);
  const menu = [
    ...(isOrganizer && !left && group.blocker_kind !== "withdrawal" && !["Agreed", "Closed"].includes(group.state) ? [{ label: "Edit request", onSelect: () => navigate(`/new?edit=${group.id}`) }] : []),
    ...(sharingAvailable && !left ? [{ label: "Sharing", onSelect: () => setSharing(true) }] : []),
    ...(!left ? [{ label: "Leave group", danger: true, onSelect: () => onAction("withdraw") }] : []),
    ...(isOrganizer && !left && group.state !== "Closed" ? [{ label: "Close group", danger: true, onSelect: () => onAction("close") }] : []),
  ];
  const title = groupTitle(group, me.id);
  const coverLine = myTurn ? "Your turn to approve." : waiting ?? status.text;
  return <div className={`group-page tinted ${groupTone(group.id)}`}><div className="group-inner">
    <header className="group-cover">
      <div className="group-cover-top">
        <Link to="/" className="group-back"><Icon name="chevron-left" />Home</Link>
        <Menu items={menu} />
      </div>
      <h1>{title}</h1>
      <div className="group-cover-meta">
        <Avatars names={group.members.map((m) => m.name)} />
        <span>{joinNames(group.members.map((m) => m.owner_id === me.id ? "you" : m.name))}</span>
      </div>
      <p className={`group-cover-status ${myTurn ? "accent" : ["ok", "bad", "warn"].includes(status.tone) ? status.tone : ""}`}>{coverLine}</p>
    </header>
    {error && <div role="alert" className="banner bad">{error}</div>}
    {left && <div className="banner"><span className="grow">You left this group.</span>{data.withdrawal_pending && <Status status={{ text: "Not sent yet", tone: "" }} />}</div>}
    {working && <div className="progress" aria-label={status.text} />}
    {sharing && <SharingPanel group={group} me={me} onDone={() => { setSharing(false); onReload(); }} />}
    {reopen && <div className="banner"><span className="grow">Your information changed{reopen.reason ? `: ${reopen.reason}` : "."} Reopen the plan?</span>
      <button className="btn" disabled={busy} onClick={() => onAction("reopen", { reopen: false })}>Keep</button>
      <button className="btn primary" disabled={busy} onClick={() => onAction("reopen", { reopen: true })}>Reopen</button>
    </div>}
    {group.state === "Blocked" && <div className="banner bad">
      <div className="grow"><strong>{group.blocker_kind === "information" ? "Needs more details" : group.blocker_kind === "check" ? "A check didn't finish" : ["offline", "join", "planner", "planning_limit"].includes(group.blocker_kind) ? "Planning stopped" : "No plan works yet"}</strong>
        <div className="muted">{group.blocker}</div></div>
      {!left && group.blocker_kind !== "withdrawal" && (["no_plan", "information", "planning_limit"].includes(group.blocker_kind) ? isOrganizer && group.retries < group.limits.max_request_retries &&
        <button className="btn primary" onClick={() => navigate(`/new?edit=${group.id}`)}>Edit request</button>
        : <button className="btn primary" disabled={busy} onClick={() => onAction("resume")}>Try again</button>)}
    </div>}
    <div className="group-layout">
      <Conversation data={data} me={me} colors={colors} onReload={onReload} messagingAvailable={messagingAvailable && !left} isOrganizer={isOrganizer} working={working} />
      <aside className="group-plan-column">
        {data.owner_questions?.map((question) => <OwnerQuestion key={question.id} question={question} onDone={onReload} />)}
        {current && <section className={`card invite-card ${group.state === "Agreed" ? "agreed" : ""}`} aria-label="Plan">
          <h2>{group.state === "Agreed" ? "Everyone's in" : group.state === "Blocked" ? "Last plan" : "The plan"}</h2>
          <InvitePlan fields={fields} terms={current.terms} previous={previous?.terms} timeZone={me.timezone} />
          <div className="plan-people">{group.members.map((m) => {
            const line = m.owner_id === me.id && myTurn ? { text: "Your call", tone: "text-accent" }
              : memberLine(m, group, current, fields);
            return <div key={m.owner_id} className="plan-person">
              <Speaker actor={{ role: "person", name: m.name, owner_id: m.owner_id, key: `person:${m.owner_id}` }} viewer={me.id} colors={colors} small />
              <span className={`plan-person-state ${line.tone}`}>{line.text}</span>
            </div>;
          })}</div>
          {myTurn && <div className="group-decisions">
            <button className="btn lg" disabled={busy} onClick={() => onAction("decide", { proposal_id: current.id, decision: "reject" })}>Decline</button>
            <button className="btn primary lg" disabled={busy} onClick={() => onAction("decide", { proposal_id: current.id, decision: "approve" })}>Approve</button>
          </div>}
          {mine?.outcome?.status === "review_needed" && <p className="muted">The plan changed before your decision was recorded.</p>}
          {sharingAvailable && <Link to={`/calendar?group=${encodeURIComponent(group.id)}${calendarDate ? `&date=${encodeURIComponent(calendarDate)}` : ""}`} className="group-calendar-link">
            <Icon name={group.state === "Agreed" ? "check" : "calendar"} /><span className="grow">{group.state === "Agreed" ? data.calendar_sync?.status === "synced" && data.calendar_sync?.event?.proposal_id === current.id ? "On your calendar" : "Adding to your calendar" : "See it on your calendar"}</span><Icon name="chevron-right" />
          </Link>}
        </section>}
        {sharingAvailable && current && <PrivateEvidence group={group} evidence={data.private_evidence} timeZone={me.timezone} />}
        <details className="fold group-request"><summary><Icon name="chevron-right" />Request</summary>
          <dl className="plan">{requestRows(group, me.timezone).map((r) =>
            <div key={r.label} style={{ display: "contents" }}><dt>{r.label}</dt><dd>{r.value}</dd></div>)}
            {group.request.details && <div style={{ display: "contents" }}><dt>Details</dt><dd>{group.request.details}</dd></div>}
          </dl>
          <ResearchSources sources={group.request.research?.sources} timeZone={me.timezone} />
        </details>
      </aside>
    </div>
  </div></div>;
}
