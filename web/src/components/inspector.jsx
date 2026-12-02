import { useState } from "react";
import { api } from "../api.js";
import { Icon } from "../icons.jsx";
import { inspectRow } from "../inspect.js";

export function InspectRows({ steps }) {
  if (!steps.length) return <p className="inspect-empty">No model calls recorded.</p>;
  return <ol className="inspect-rows">{steps.map((step, i) => {
    const row = inspectRow(step);
    return <li key={i}>
      <span className="inspect-job">{row.job}</span>
      {row.detail && <span className="inspect-detail">{row.detail}</span>}
      {row.seconds != null && <span className="inspect-num">{row.seconds.toFixed(1)} s</span>}
      {(row.tokens || row.count) && <span className="inspect-num">{row.tokens || row.count}</span>}
      {row.note && <span className="inspect-note">{row.note}</span>}
      {row.reasons?.map((reason, j) => <span key={j} className="inspect-reason">Rejected: {reason}</span>)}
      {row.request && <div className="inspect-raw"><div>Request</div><pre>{row.request}</pre></div>}
      {row.reply && <div className="inspect-raw"><div>Reply</div><pre>{row.reply}</pre></div>}
    </li>;
  })}</ol>;
}

export function InspectFold({ children }) {
  return <details className="fold inspect"><summary><Icon name="chevron-right" />Agent details</summary>{children}</details>;
}

export function TurnDetails({ operationId, draftId }) {
  const [steps, setSteps] = useState(null);
  if (!/^[A-Za-z0-9-]{8,64}$/.test(operationId ?? "")) return null;
  const query = draftId ? `?draft_id=${encodeURIComponent(draftId)}` : "";
  return <details className="fold inspect" onToggle={(event) => {
    if (event.currentTarget.open) api(`/api/turns/${operationId}/details${query}`).then((d) => setSteps(d.steps)).catch(() => setSteps([]));
  }}>
    <summary><Icon name="chevron-right" />Agent details</summary>
    {steps && <InspectRows steps={steps} />}
  </details>;
}
