import { useEffect, useRef, useState } from "react";
import { api } from "../api.js";
import { formatWhen, groupStatus, groupTone, reasonText, windowOf } from "../format.js";
import { whyLine } from "../plan.js";
import { blockedText, groupTitle, joinNames, ownerInputNeeded, questionStatus, speakerColors, suggestedChange, suggestionStatus, waitingText } from "../conversation.js";
import { Icon } from "../icons.jsx";
import { requestRows } from "../intake.js";
import { ApplyRequest, Conversation } from "./GroupConversation.jsx";
import { PlanDecision, PlanPeople } from "./GroupPlan.jsx";
import "./GroupPlan.css";
import { isConnected } from "../nav.js";
import { Avatars, Menu, Status, Switch } from "../components/controls.jsx";
import { GroupMark, InvitePlan, PlanProgress } from "../components/plans.jsx";
import { Link, navigate } from "../navigation.jsx";
import { OwnerQuestion } from "../components/decisions.jsx";
import { ResearchSources } from "../components/research.jsx";

function SharingPanel({ group, me, onDone }) {
  const mine = group.members.find((m) => m.owner_id === me.id);
  const [ops, setOps] = useState(new Set(mine?.shares ?? []));
  const panel = useRef(null);
  useEffect(() => { panel.current?.scrollIntoView({ block: "nearest" }); }, []);
  const toggle = (op) => setOps((s) => { const n = new Set(s); n.has(op) ? n.delete(op) : n.add(op); return n; });
  const options = [["reason_categories", "Reasons"], ["availability", "Busy times"],
    ...group.proposal_fields.filter((f) => f.type !== "datetime" && f.type !== "estimates").map((f) => [`limit:${f.name}`, `Limit on ${f.label.toLowerCase()}`])];
  const save = async () => {
    await api(`/api/groups/${group.id}/sharing`, { method: "PUT", body: { operations: ["verdict", ...ops] } });
    onDone();
  };
  return (
    <div ref={panel} className="card card-pad stack" style={{ gap: 4 }}>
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
  const verdict = { acceptable: "Works for you", objection: "Doesn't work", unknown: "Couldn't confirm", owner_input_required: "Needs your answer" }[data.verdict];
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

export function GroupView({ data, me, home, busy, error, onAction, onReload, sharingAvailable = !isConnected(me), messagingAvailable = true }) {
  const [sharing, setSharing] = useState(false);
  const { group, proposals } = data;
  const fields = group.proposal_fields;
  const current = proposals.find((p) => p.id === group.current_proposal_id);
  const [startField] = windowOf(fields) ?? [];
  const calendarDate = startField && current?.terms[startField.name];
  const previous = current && proposals.find((p) => p.id === current.predecessor_id);
  const isOrganizer = group.members.find((m) => m.role === "organizer")?.owner_id === me.id;
  const membership = group.members.find((m) => m.owner_id === me.id);
  const left = membership?.withdrawn;
  const mine = data.my_decision;
  const myTurn = !left && mine?.waiting && group.state === "AwaitingOwners" && !group.rechecking && !data.owner_questions?.length;
  const reopen = home?.reopen?.find((r) => r.group_id === group.id);
  const activeMembers = group.members.filter((m) => !m.withdrawn);
  const activeIds = new Set(activeMembers.map((m) => m.owner_id));
  const evaluated = current ? new Set(current.evaluations.filter((e) => !e.late && e.purpose === "evaluate" && activeIds.has(e.owner_id)).map((e) => e.owner_id)).size : 0;
  const decided = current ? current.decisions.filter((d) => activeIds.has(d.owner_id)).length : 0;
  const status = groupStatus({ ...group, checked: evaluated, waitingOn: activeMembers.length - decided }, { waiting: myTurn });
  const working = !left && (["Gathering", "Revising", "Evaluating"].includes(group.state)
    || (group.state === "AwaitingOwners" && group.rechecking));
  const colors = speakerColors(group.members);
  const waiting = waitingText(group, current);
  const menu = [
    ...(isOrganizer && !left && group.blocker_kind !== "withdrawal" && !["Agreed", "Closed"].includes(group.state) ? [{ label: "Edit request", onSelect: () => navigate(`/new?edit=${group.id}`) }] : []),
    ...(isOrganizer && data.planning_chat ? [{ label: "Planning chat", onSelect: () => navigate(`/groups/${group.id}/planning`) }] : []),
    ...(sharingAvailable && !left ? [{ label: "Sharing", onSelect: () => setSharing(true) }] : []),
    ...(!left ? [{ label: "Leave group", danger: true, onSelect: () => onAction("withdraw") }] : []),
    ...(isOrganizer && !left && group.state !== "Closed" ? [{ label: "Close group", danger: true, onSelect: () => onAction("close") }] : []),
  ];
  const title = groupTitle(group, me.id);
  const suggestion = suggestionStatus(group, me.id);
  const change = isOrganizer && !left && suggestion ? suggestedChange(data, me.timezone) : null;
  const asking = questionStatus(group, current, me.id);
  const checkAgain = isConnected(me) && !left && ownerInputNeeded(group, current, me.id);
  const coverLine = suggestion ?? asking ?? (myTurn ? "Your turn to approve." : waiting ?? status.text);
  const needsMe = suggestion ? isOrganizer && !left : asking ? Boolean(data.owner_questions?.length) : myTurn;
  // A notice under the cover already says what the status line would.
  const noticed = Boolean(data.owner_questions?.length || change || checkAgain) || (group.state === "Blocked" && !suggestion);
  // The viewer's own note behind their own objection; it stays in their app.
  const myReason = group.state === "Blocked" && data.private_evidence?.verdict === "objection"
    ? data.private_evidence.sources?.find((source) => source.kind === "note" && source.quote) : null;
  return <div className={`group-page tinted ${groupTone(group.id)}`}><div className="group-inner">
    <header className="group-cover">
      <div className="group-cover-top">
        <Link to="/" className="group-back"><Icon name="chevron-left" />Home</Link>
        <Menu items={menu} />
      </div>
      <div className="group-title">
        <GroupMark group={group} title={title} timeZone={me.timezone} />
        <h1>{title}</h1>
      </div>
      <PlanProgress group={group} />
      <div className="group-cover-meta">
        <Avatars names={activeMembers.map((m) => m.name)} />
        <span>{joinNames(activeMembers.map((m) => m.owner_id === me.id ? "you" : m.name))}</span>
      </div>
      {!noticed && <p className={`group-cover-status ${needsMe ? "accent" : !suggestion && !asking && ["ok", "bad", "warn"].includes(status.tone) ? status.tone : ""}`}>{coverLine}</p>}
    </header>
    {error && <div role="alert" className="banner bad">{error}</div>}
    {left && <div className="banner"><span className="grow">{membership?.removed ? "You were removed from this group." : "You left this group."}</span>{data.withdrawal_pending && <Status status={{ text: "Not sent yet", tone: "" }} />}</div>}
    {working && <div className="progress" aria-label={status.text} />}
    {sharing && <SharingPanel group={group} me={me} onDone={() => { setSharing(false); onReload(); }} />}
    {reopen && <div className="banner"><span className="grow">Your information changed{reopen.reason ? `: ${reopen.reason}` : "."} Reopen the plan?</span>
      <button className="btn" disabled={busy} onClick={() => onAction("reopen", { reopen: false })}>Keep</button>
      <button className="btn primary" disabled={busy} onClick={() => onAction("reopen", { reopen: true })}>Reopen</button>
    </div>}
    {data.owner_questions?.map((question) => <OwnerQuestion key={question.id} question={question} onDone={onReload} />)}
    {checkAgain && <div className="banner notice"><p>{asking}</p>
      <button className="btn primary" disabled={busy} onClick={() => onAction("check-again")}>Check again</button>
    </div>}
    {change && <div className="banner notice"><p>{suggestion}{change.when && ` New time: ${change.when}.`}</p>
      <ApplyRequest draft={change.draft} group={group} onReload={onReload} />
    </div>}
    {group.state === "Blocked" && <div className="banner notice bad">
      <p>{blockedText(group, me.id, myReason)}</p>
      {!left && group.blocker_kind !== "withdrawal" && (["no_plan", "information", "planning_limit"].includes(group.blocker_kind) ? isOrganizer && group.retries < group.limits.max_request_retries &&
        <button className="btn primary" onClick={() => navigate(`/new?edit=${group.id}`)}>Edit request</button>
        : <button className="btn primary" disabled={busy} onClick={() => onAction("resume")}>Try again</button>)}
    </div>}
    <div className="group-layout">
      <Conversation data={data} me={me} colors={colors} onReload={onReload} messagingAvailable={messagingAvailable && !left} isOrganizer={isOrganizer} working={working} ownerApp={sharingAvailable} />
      <aside className="group-plan-column">
        {current && <section className={`card invite-card ${group.state === "Agreed" ? "agreed" : ""}`} aria-label="Plan">
          <h2>{group.state === "Agreed" ? "Everyone's in" : group.state === "Blocked" ? "Last plan" : "The plan"}</h2>
          <InvitePlan fields={fields} terms={current.terms} previous={previous?.terms} timeZone={me.timezone} why={whyLine(group, current, me.id)} />
          <PlanPeople group={group} proposal={current} me={me} colors={colors} myTurn={myTurn} sharingAvailable={sharingAvailable} onChangeSharing={() => setSharing(true)} onReload={onReload} />
          {myTurn && <PlanDecision group={group} proposal={current} busy={busy} onAction={onAction} onReload={onReload} messagingAvailable={messagingAvailable} timeZone={me.timezone} />}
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
