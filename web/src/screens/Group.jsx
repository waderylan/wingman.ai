import { useState } from "react";
import { api } from "../api.js";
import { formatMoney, formatValue, formatWhen, groupStatus, planRows, reasonText } from "../format.js";
import { Icon } from "../icons.jsx";
import { useApp } from "../main.jsx";
import { Avatar, Menu, Plan, Status, Switch, TypeIcon, navigate, usePoll } from "../ui.jsx";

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
  const soft = evaluation.reasons.map((r) => reasonText(r, fields)).join(" · ");
  if (group.state === "AwaitingOwners") return { text: soft ? `Waiting · ${soft}` : "Waiting", tone: "muted" };
  return { text: soft, tone: "muted" };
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
      ? v.map((c) => (typeof c === "object" ? `${c.value} · ${formatMoney(c.price)}` : formatValue(target, c))).join(", ")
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

export function GroupPage({ groupId }) {
  const { me, home, reloadHome } = useApp();
  const { data, error, reload } = usePoll(`/api/groups/${groupId}`, 2);
  const [busy, setBusy] = useState(false);
  const [sharing, setSharing] = useState(false);
  if (error?.status === 403 || error?.status === 404) return <div className="empty">Not found</div>;
  if (!data) return null;
  const { group, proposals, events } = data;
  const fields = group.proposal_fields;
  const current = proposals.find((p) => p.id === group.current_proposal_id);
  const previous = current && proposals.find((p) => p.id === current.predecessor_id);
  const organizer = group.members.find((m) => m.role === "organizer");
  const isOrganizer = organizer?.owner_id === me.id;
  const mine = data.my_decision;
  const myTurn = mine?.waiting && group.state === "AwaitingOwners" && !group.rechecking;
  const reopen = home?.reopen?.find((r) => r.group_id === group.id);
  const evaluated = current ? new Set(current.evaluations.filter((e) => !e.late && e.purpose === "evaluate").map((e) => e.name)).size : 0;
  const decided = current ? current.decisions.length : 0;
  const status = groupStatus({ ...group, checked: evaluated, waitingOn: group.members.length - decided }, { waiting: myTurn });
  const working = ["Gathering", "Revising", "Evaluating"].includes(group.state) || group.rechecking;

  const act = async (path, body) => {
    setBusy(true);
    try {
      await api(path, { method: "POST", body });
    } finally {
      setBusy(false);
      reload();
      reloadHome();
    }
  };
  const decide = (decision) => act(`/api/groups/${group.id}/decide`, { proposal_id: group.current_proposal_id, decision });
  const menu = [
    ...(isOrganizer && group.state === "Blocked" ? [{ label: "Edit request", onSelect: () => navigate(`/new?edit=${group.id}`) }] : []),
    { label: "Sharing", onSelect: () => setSharing(true) },
    ...(isOrganizer && group.state !== "Closed" ? [{ label: "Close group", danger: true, onSelect: () => act(`/api/groups/${group.id}/close`) }] : []),
  ];
  const history = proposals.filter((p) => p.id !== group.current_proposal_id).reverse();

  return (
    <div className="stack" style={{ gap: 24 }}>
      <div className="page-head" style={{ marginBottom: 0 }}>
        <TypeIcon icon={group.icon} />
        <div className="grow">
          <h1 className="truncate">{group.title}</h1>
        </div>
        <Status status={status} />
        <Menu items={menu} />
      </div>
      {working && <div className="progress" aria-hidden="true" />}
      {sharing && <SharingPanel group={group} me={me} onDone={() => { setSharing(false); reload(); }} />}

      {reopen && (
        <div className="banner">
          <span className="grow">Conflicts with your calendar</span>
          <button className="btn" disabled={busy} onClick={() => act(`/api/groups/${group.id}/reopen`, { reopen: false })}>Keep</button>
          <button className="btn primary" disabled={busy} onClick={() => act(`/api/groups/${group.id}/reopen`, { reopen: true })}>Reopen</button>
        </div>
      )}

      {group.state === "Blocked" && (
        <div className="banner bad">
          <div className="grow">
            <div style={{ fontWeight: 600 }}>{group.blocker_kind === "offline" || group.blocker_kind === "join" ? "Stopped" : "No plan found"}</div>
            <div className="small muted">{group.blocker}</div>
          </div>
          {group.blocker_kind === "no_plan"
            ? isOrganizer && group.retries < group.limits.max_request_retries &&
              <button className="btn primary" onClick={() => navigate(`/new?edit=${group.id}`)}>Edit request</button>
            : <button className="btn primary" disabled={busy} onClick={() => act(`/api/groups/${group.id}/resume`)}>Try again</button>}
        </div>
      )}

      {current ? (
        <section className="card card-pad stack" style={{ gap: 12 }}>
          <div className="row">
            <h2 className="grow">{group.state === "Agreed" ? "Agreed plan" : group.state === "Blocked" ? "Last plan" : "Plan"}</h2>
          </div>
          <Plan fields={fields} terms={current.terms} previous={previous?.terms} timeZone={me.timezone} />
        </section>
      ) : null}

      <section className="section">
        <h3>People</h3>
        <div className="list">
          {group.members.map((m) => {
            const line = m.owner_id === me.id && myTurn
              ? { text: "Your turn", tone: "text-accent" } : memberLine(m, group, current, fields);
            return (
              <div key={m.owner_id} className="item">
                <Avatar name={m.name} />
                <span className="grow">{m.owner_id === me.id ? "You" : m.name}</span>
                <span className={`small ${line.tone}`} style={{ textAlign: "right" }}>{line.text}</span>
              </div>
            );
          })}
        </div>
      </section>

      <details className="fold">
        <summary><Icon name="chevron-right" />Request</summary>
        <dl className="plan" style={{ padding: "8px 0" }}>
          {requestRows(group, me.timezone).map((r) => (
            <div key={r.label} style={{ display: "contents" }}><dt>{r.label}</dt><dd>{r.value}</dd></div>
          ))}
          {group.request.details && <div style={{ display: "contents" }}><dt>Details</dt><dd>{group.request.details}</dd></div>}
        </dl>
      </details>

      {history.length > 0 && (
        <details className="fold">
          <summary><Icon name="chevron-right" />History</summary>
          <div className="list">
            {history.map((p) => {
              const objections = p.evaluations.filter((e) => e.verdict === "objection" && !e.late);
              const declines = p.decisions.filter((d) => d.decision === "reject");
              const outcome = p.status === "agreed" ? "Agreed" : objections.length
                ? objections.map((e) => `${e.name} · ${e.reasons.filter((r) => r.category !== "soft_preference").map((r) => reasonText(r, fields)).join(", ")}`).join("; ")
                : declines.length ? `Declined by ${declines.map((d) => d.name).join(", ")}` : p.agreed_at ? "Earlier plan" : "Replaced";
              return (
                <div key={p.id} className="item">
                  <span className="small faint" style={{ width: 24 }}>v{p.version}</span>
                  <span className="grow small truncate">{planRows(fields, p.terms, me.timezone).slice(0, 2).map((r) => r.value).join(" · ")}</span>
                  <span className="small muted" style={{ textAlign: "right" }}>{outcome}</span>
                </div>
              );
            })}
          </div>
        </details>
      )}

      <details className="fold">
        <summary><Icon name="chevron-right" />Activity</summary>
        <div className="activity">
          {events.map((e) => (
            <div key={e.seq} className="mono">
              {new Date(e.at).toLocaleTimeString("en-US", { timeZone: me.timezone, hour: "numeric", minute: "2-digit", second: "2-digit" })}  {e.text}
            </div>
          ))}
          {proposals.flatMap((p) => p.evaluations.map((e) => (
            <div key={`${p.id}-${e.name}-${e.purpose}`} className="mono">v{p.version} {e.purpose} {e.name}: A2A task {e.a2a_task_id}</div>
          )))}
        </div>
      </details>

      {myTurn && (
        <div className="decision-bar">
          <button className="btn lg" disabled={busy} onClick={() => decide("reject")}>Decline</button>
          <button className="btn primary lg" disabled={busy} onClick={() => decide("approve")}>Approve</button>
        </div>
      )}
      {mine?.outcome?.status === "review_needed" && <div className="small muted">Replaced before your decision was recorded</div>}
    </div>
  );
}
