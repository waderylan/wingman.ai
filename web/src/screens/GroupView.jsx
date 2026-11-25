import { useEffect, useRef, useState } from "react";
import { api } from "../api.js";
import { formatMoney, formatValue, formatWhen, groupStatus, reasonText, windowOf } from "../format.js";
import { groupConversation, groupTitle, speakerColors, waitingText } from "../conversation.js";
import { Icon } from "../icons.jsx";
import { choiceText } from "../intake.js";
import { Menu, Plan, Status, Switch, TypeIcon, navigate } from "../ui.jsx";

function memberLine(member, group, proposal, fields) {
  if (!member.joined) return { text: group.state === "Blocked" ? "Not joined" : "Joining", tone: "muted" };
  if (!proposal) return { text: "", tone: "muted" };
  const decision = proposal.decisions.find((d) => d.name === member.name);
  const evaluation = proposal.evaluations.filter((e) => e.name === member.name && !e.late)
    .sort((a, b) => (a.purpose === "recheck") - (b.purpose === "recheck")).pop();
  const delivery = proposal.deliveries.find((d) => d.name === member.name && d.status !== "done");
  if (group.state === "Agreed") return { text: "Approved", tone: "text-ok" };
  if (evaluation?.verdict === "objection") {
    return { text: evaluation.reasons.filter((r) => r.category !== "soft_preference").map((r) => reasonText(r, fields)).join(" · ") || "Objects", tone: "text-bad" };
  }
  if (decision) return { text: decision.decision === "approve" ? "Approved" : "Declined", tone: decision.decision === "approve" ? "text-ok" : "text-bad" };
  if (delivery && (delivery.attempts > 0 || delivery.status === "failed")) return { text: "Offline", tone: "text-bad" };
  if (!evaluation) return { text: group.state === "Evaluating" ? "Checking" : "", tone: "muted" };
  if (evaluation.verdict === "unknown") return { text: "Could not confirm", tone: "muted" };
  if (evaluation.verdict === "owner_input_required") return { text: "Owner review needed", tone: "muted" };
  const soft = evaluation.reasons.map((r) => reasonText(r, fields)).join(" · ");
  if (group.state === "AwaitingOwners") return { text: soft ? `No objections · ${soft}` : "No objections · approval needed", tone: "muted" };
  return { text: soft || "No objections", tone: "muted" };
}

function requestRows(group, timeZone) {
  const values = group.request.values;
  const rows = [];
  const earliest = group.request_fields.find((f) => f.role === "window_earliest");
  const latest = group.request_fields.find((f) => f.role === "window_latest");
  if (earliest && latest && values[earliest.name]) {
    rows.push({ label: "Between", value: formatWhen(values[earliest.name], values[latest.name], timeZone) });
  }
  for (const f of group.request_fields) {
    const v = values[f.name];
    if (v == null || v === "" || f === earliest || f === latest || (Array.isArray(v) && !v.length)) continue;
    const target = group.proposal_fields.find((p) => p.name === f.choices_for);
    const value = Array.isArray(v)
      ? v.map((c) => (typeof c === "object" ? choiceText(c, formatMoney) : formatValue(target, c))).join(", ")
      : f.unit === "usd" ? formatMoney(v) : f.unit === "minutes" ? `${v} min` : String(v);
    rows.push({ label: f.label, value });
  }
  return rows;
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
  return <span className={`speaker ${actor.role}`} style={{ "--speaker-hue": colors[actor.key] }}>
    <span className={`speaker-avatar ${small ? "small-avatar" : ""}`} aria-hidden="true">
      {actor.role === "coordinator" ? <Icon name="list-checks" /> : actor.name.slice(0, 1)}
    </span>
    <span className="speaker-name">{label}</span>
    {own && <span className="speaker-own">{actor.role === "person" ? "You" : "Your representative"}</span>}
  </span>;
}

function Conversation({ data, me, colors }) {
  const entries = groupConversation(data);
  const scroll = useRef(null);
  const follow = useRef(true);
  const last = entries.at(-1)?.id;
  useEffect(() => {
    if (follow.current && scroll.current) scroll.current.scrollTop = scroll.current.scrollHeight;
  }, [last]);
  const fields = data.group.proposal_fields;
  return <section className="conversation-panel" aria-label="Coordination conversation">
    <div className="conversation-heading"><h2>Conversation</h2><span className="small muted">{data.group.members.length} people · Coordinator</span></div>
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
            <details className="fold message-details">
              <summary><Icon name="chevron-right" />{entry.technicalLabel ?? "Details"}</summary>
              <pre>{JSON.stringify(entry.details, null, 2)}</pre>
            </details>
          </div>
        </li>)}
      </ol>
    </div>
  </section>;
}

export function GroupView({ data, me, home, busy, error, onAction, onReload, sharingAvailable = true }) {
  const [sharing, setSharing] = useState(false);
  const [planOpen, setPlanOpen] = useState(() => window.innerWidth > 950);
  useEffect(() => {
    const media = window.matchMedia("(min-width: 951px)");
    const changed = () => setPlanOpen(media.matches);
    media.addEventListener("change", changed);
    return () => media.removeEventListener("change", changed);
  }, []);
  const { group, proposals } = data;
  const fields = group.proposal_fields;
  const current = proposals.find((p) => p.id === group.current_proposal_id);
  const [startField] = windowOf(fields) ?? [];
  const calendarDate = startField && current?.terms[startField.name];
  const previous = current && proposals.find((p) => p.id === current.predecessor_id);
  const isOrganizer = group.members.find((m) => m.role === "organizer")?.owner_id === me.id;
  const mine = data.my_decision;
  const myTurn = mine?.waiting && group.state === "AwaitingOwners" && !group.rechecking;
  const reopen = home?.reopen?.find((r) => r.group_id === group.id);
  const evaluated = current ? new Set(current.evaluations.filter((e) => !e.late && e.purpose === "evaluate").map((e) => e.name)).size : 0;
  const decided = current ? current.decisions.length : 0;
  const status = groupStatus({ ...group, checked: evaluated, waitingOn: group.members.length - decided }, { waiting: myTurn });
  const working = ["Gathering", "Revising", "Evaluating"].includes(group.state)
    || (group.state === "AwaitingOwners" && group.rechecking);
  const colors = speakerColors(group.members);
  const waiting = waitingText(group, current);
  const menu = [
    ...(isOrganizer && group.state === "Blocked" ? [{ label: "Edit request", onSelect: () => navigate(`/new?edit=${group.id}`) }] : []),
    ...(sharingAvailable ? [{ label: "Sharing", onSelect: () => setSharing(true) }] : []),
    ...(isOrganizer && group.state !== "Closed" ? [{ label: "Close group", danger: true, onSelect: () => onAction("close") }] : []),
  ];
  return <div className="group-page stack" style={{ gap: 20 }}>
    <div className="page-head" style={{ marginBottom: 0 }}>
      <a href="/" className="btn ghost icon-only" aria-label="Back to groups"><Icon name="chevron-left" /></a>
      <TypeIcon icon={group.icon} /><h1>{groupTitle(group, me.id)}</h1><Status status={status} /><Menu items={menu} />
    </div>
    {error && <div role="alert" className="banner bad">{error}</div>}
    {working && <div className="progress" aria-label={status.text} />}
    {sharing && <SharingPanel group={group} me={me} onDone={() => { setSharing(false); onReload(); }} />}
    {reopen && <div className="banner"><span className="grow">Your information changed</span>
      <button className="btn" disabled={busy} onClick={() => onAction("reopen", { reopen: false })}>Keep</button>
      <button className="btn primary" disabled={busy} onClick={() => onAction("reopen", { reopen: true })}>Reopen</button>
    </div>}
    {group.state === "Blocked" && <div className="banner bad">
      <div className="grow"><strong>{group.blocker_kind === "information" ? "Needs details" : ["offline", "join"].includes(group.blocker_kind) ? "Stopped" : "No plan found"}</strong>
        <div className="small muted">{group.blocker}</div></div>
      {["no_plan", "information"].includes(group.blocker_kind) ? isOrganizer && group.retries < group.limits.max_request_retries &&
        <button className="btn primary" onClick={() => navigate(`/new?edit=${group.id}`)}>Edit request</button>
        : <button className="btn primary" disabled={busy} onClick={() => onAction("resume")}>Try again</button>}
    </div>}
    <div className="group-layout">
      <Conversation data={data} me={me} colors={colors} />
      <aside className="group-plan-column">
        {current && <details className={`card current-plan ${group.state === "Agreed" ? "agreed-plan-card" : ""}`} open={planOpen}
          onToggle={(e) => setPlanOpen(e.currentTarget.open)}>
          <summary><h2>{group.state === "Agreed" ? "Agreed plan" : group.state === "Blocked" ? "Last plan" : "Current plan"}</h2>
            <span className="small muted">Plan {current.version}</span><Icon name="chevron-right" /></summary>
          <div className="current-plan-body">
            <Plan fields={fields} terms={current.terms} previous={previous?.terms} timeZone={me.timezone} />
            {sharingAvailable && <a href={`/calendar?group=${encodeURIComponent(group.id)}${calendarDate ? `&date=${encodeURIComponent(calendarDate)}` : ""}`} className="btn group-calendar-link">
              <Icon name="calendar" />Calendar<Icon name="chevron-right" />
            </a>}
            <div className="plan-people">{group.members.map((m) => {
              const line = m.owner_id === me.id && myTurn ? { text: "Your approval needed", tone: "text-accent" }
                : memberLine(m, group, current, fields);
              return <div key={m.owner_id} className="plan-person">
                <Speaker actor={{ role: "person", name: m.name, owner_id: m.owner_id, key: `person:${m.owner_id}` }} viewer={me.id} colors={colors} small />
                <span className={`small ${line.tone}`}>{line.text}</span>
              </div>;
            })}</div>
            {waiting && <p className="small muted" role="status">{waiting}</p>}
            {myTurn && <div className="group-decisions">
              <button className="btn lg" disabled={busy} onClick={() => onAction("decide", { proposal_id: current.id, decision: "reject" })}>Decline</button>
              <button className="btn primary lg" disabled={busy} onClick={() => onAction("decide", { proposal_id: current.id, decision: "approve" })}>Approve</button>
            </div>}
            {mine?.outcome?.status === "review_needed" && <p className="small muted">Replaced before your decision was recorded</p>}
          </div>
        </details>}
        <details className="fold group-request"><summary><Icon name="chevron-right" />Original request</summary>
          <dl className="plan">{requestRows(group, me.timezone).map((r) =>
            <div key={r.label} style={{ display: "contents" }}><dt>{r.label}</dt><dd>{r.value}</dd></div>)}
            {group.request.details && <div style={{ display: "contents" }}><dt>Details</dt><dd>{group.request.details}</dd></div>}
          </dl>
        </details>
      </aside>
    </div>
  </div>;
}
