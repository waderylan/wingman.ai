import { useState } from "react";
import { api } from "../api.js";
import { formatWhen, groupStatus, groupTone, reasonText, windowOf } from "../format.js";
import { groupTitle, joinNames, speakerColors, waitingText } from "../conversation.js";
import { Icon } from "../icons.jsx";
import { requestRows } from "../intake.js";
import { Conversation, Speaker } from "./GroupConversation.jsx";
import { Avatars, InvitePlan, Link, Menu, OwnerQuestion, PlanProgress, Status, Switch, navigate, ResearchSources } from "../ui.jsx";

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
      <PlanProgress group={group} />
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
