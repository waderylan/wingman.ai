import { changedRows, groupTone, PLAN_STEPS, planStep, windowOf } from "../format.js";

export function PlanProgress({ group, compact = false }) {
  const step = planStep(group);
  if (step == null) return null;
  const stuck = group.state === "Blocked";
  return <ol className={`plan-progress ${compact ? "compact" : ""} ${stuck ? "stuck" : ""}`} aria-label={`Step ${step + 1} of 4: ${PLAN_STEPS[step]}`}>
    {PLAN_STEPS.map((label, i) => <li key={label} className={i < step ? "done" : i === step ? "current" : ""} aria-current={i === step ? "step" : undefined}>
      {!compact && <span>{label}</span>}
    </li>)}
  </ol>;
}

export function GroupMark({ group, title, timeZone, size = "" }) {
  const [start] = windowOf(group.proposal_fields) ?? [];
  const at = start && group.terms?.[start.name];
  const date = at ? new Date(at) : null;
  return <span className={`group-mark ${size} ${groupTone(group.id)}`} aria-hidden="true">
    {date ? <><b>{date.toLocaleDateString("en-US", { day: "numeric", timeZone })}</b>
      <span>{date.toLocaleDateString("en-US", { weekday: "short", timeZone })}</span></>
      : <b>{(title ?? group.title ?? "?").slice(0, 1).toUpperCase()}</b>}
  </span>;
}

export function Plan({ fields, terms, previous, timeZone }) {
  return (
    <dl className="plan">
      {changedRows(fields, previous, terms, timeZone).map((row) => (
        <div key={row.key} style={{ display: "contents" }}>
          <dt>{row.label}</dt>
          <dd className={row.before ? "changed" : ""}>
            {row.value}
            {row.before && <span className="was">{row.before}</span>}
          </dd>
        </div>
      ))}
    </dl>
  );
}

export function InvitePlan({ fields, terms, previous, timeZone, why }) {
  const window = windowOf(fields);
  const rows = changedRows(fields, previous, terms, timeZone);
  const when = rows.find((r) => r.key === "when");
  const start = when && new Date(terms[window[0].name]);
  const end = when && new Date(terms[window[1].name]);
  const day = (d) => d.toLocaleDateString("en-US", { weekday: "long", month: "long", day: "numeric", timeZone });
  const time = (d, zone) => d.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit", timeZone, ...(zone ? { timeZoneName: "short" } : {}) });
  return <div className="invite-plan">
    {when && <div className={`invite-when ${when.before ? "changed" : ""}`}>
      <div className="invite-date">{day(start)}</div>
      <div className="invite-time">{day(start) === day(end) ? `${time(start)} to ${time(end, true)}` : `to ${day(end)}, ${time(end, true)}`}</div>
      {when.before && <s className="was">Was {when.before}</s>}
      {why && <p className="invite-why">{why}</p>}
    </div>}
    <dl className="invite-facts">{rows.filter((r) => r.key !== "when").map((r) => <div key={r.key} className={r.before ? "changed" : ""}>
      <dt>{r.label}</dt><dd>{r.value}{r.before && <s className="was">Was {r.before}</s>}</dd>
    </div>)}</dl>
  </div>;
}
