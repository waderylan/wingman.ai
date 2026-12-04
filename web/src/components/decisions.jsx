import { useState } from "react";
import { api } from "../api.js";
import { ruleText } from "../format.js";

export function OwnerQuestion({ question, onDone }) {
  const [answer, setAnswer] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const submit = async (message) => {
    if (!message.trim() || busy) return;
    setBusy(true); setError("");
    try {
      await api(`/api/questions/${question.id}/answer`, { method: "POST", body: { message: message.trim() } });
      await onDone();
    } catch (e) { setError(e.message); }
    finally { setBusy(false); }
  };
  const send = (event) => { event.preventDefault(); submit(answer); };
  if (question.kind === "note_conflict") {
    return <section className="banner notice" aria-label="Your answer is needed">
      <p>{question.question}</p>
      <button className="btn" disabled={busy} onClick={() => submit("keep")}>Doesn't work for me</button>
      <button className="btn primary" disabled={busy} onClick={() => submit("allow")}>It's fine this time</button>
      {error && <p className="text-bad" role="alert">{error}</p>}
    </section>;
  }
  return <form className="banner notice" onSubmit={send}>
    <p>{question.question}</p>
    <textarea className="textarea" aria-label="Answer" value={answer} maxLength={2000}
      onChange={(e) => setAnswer(e.target.value)} disabled={busy} />
    <button className="btn primary" disabled={!answer.trim() || busy}>Send</button>
    {error && <p className="text-bad" role="alert">{error}</p>}
  </form>;
}

export function RuleReview({ preference, before, fields, conditionClass = "rule-line", beforeClass = "small faint" }) {
  const condition = ruleText(preference ?? before, fields);
  const oldCondition = preference && before ? ruleText(before, fields) : null;
  const priority = (kind) => kind === "hard" ? "Must-have" : "Preference";
  return <>
    {preference && before && preference.kind !== before.kind && <div className="small muted">{priority(before.kind)} → {priority(preference.kind)}</div>}
    <div className={conditionClass}>{condition}</div>
    {oldCondition && oldCondition !== condition && <div className={beforeClass} style={{ textDecoration: "line-through" }}>{oldCondition}</div>}
  </>;
}

export function ConfirmCard({ item, domains, onDone }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const domain = domains?.[0];
  const priorityChanged = item.preference && item.before && item.preference.kind !== item.before.kind;
  const verb = !item.preference ? "Remove must-have" : priorityChanged
    ? item.preference.kind === "hard" ? "Make must-have" : "Make preference"
    : `${item.before ? "Change" : "Add"} ${item.preference.kind === "hard" ? "must-have" : "preference"}`;
  const choose = async (choice) => {
    setBusy(true);
    setError("");
    try {
      await api(`/api/confirm/${item.thread_id}`, { method: "POST", body: { choice } });
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
      onDone?.();
    }
  };
  return (
    <div className="confirm">
      <div className="small muted">{verb}</div>
      <RuleReview preference={item.preference} before={item.before} fields={domain?.proposal_fields} />
      {error && <div role="alert" className="small text-bad">{error}</div>}
      <div className="row" style={{ justifyContent: "flex-end" }}>
        <button className="btn" disabled={busy} onClick={() => choose("cancel")}>Cancel</button>
        <button className="btn primary" disabled={busy} onClick={() => choose("confirm")}>Confirm</button>
      </div>
    </div>
  );
}
