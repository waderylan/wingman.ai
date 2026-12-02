import { useEffect, useRef, useState } from "react";
import { api } from "../api.js";
import { joinNames } from "../conversation.js";
import { DECLINE_REASONS } from "../format.js";
import { Icon } from "../icons.jsx";
import { changeOptions, checkOf, declinedText, memberLine, sharedItems, whenLabel } from "../plan.js";
import { Speaker } from "./GroupConversation.jsx";

function ChangeMenu({ group, proposal, busy, onAction, onReload }) {
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const ref = useRef(null);
  useEffect(() => {
    if (!open) return;
    const close = (e) => { if (!ref.current?.contains(e.target)) setOpen(false); };
    const escape = (e) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", escape);
    return () => { document.removeEventListener("mousedown", close); document.removeEventListener("keydown", escape); };
  }, [open]);
  const send = async (message) => {
    if (!message.trim() || sending) return;
    setSending(true); setError("");
    try {
      await api(`/api/groups/${group.id}/messages`, { method: "POST", body: { message: message.trim(), operation_id: crypto.randomUUID() }, timeoutMs: 60000 });
      setText(""); setOpen(false);
      onReload();
    } catch (e) { setError(e.message || "Couldn't send"); }
    finally { setSending(false); }
  };
  return <div ref={ref} className="change-wrap">
    <button className="btn lg" aria-expanded={open} aria-haspopup="menu" disabled={busy} onClick={() => setOpen(!open)}>Suggest a change</button>
    {open && <div className="menu change-menu" role="menu">
      {changeOptions(group.proposal_fields, proposal.terms).map((o) =>
        <button key={o.label} role="menuitem" disabled={sending} onClick={() => send(o.message)}>{o.label}</button>)}
      <form className="change-form" onSubmit={(e) => { e.preventDefault(); send(text); }}>
        <input className="input" aria-label="Suggest something else" placeholder="Something else" maxLength={2000} value={text} disabled={sending}
          onChange={(e) => setText(e.target.value)} />
        <button className="btn primary" disabled={!text.trim() || sending}>Send</button>
      </form>
      {sending && <p className="small muted change-note">Sending…</p>}
      {error && <p className="small text-bad change-note" role="alert">{error}</p>}
      <p className="small muted change-note change-decline">Decline this plan</p>
      {Object.entries(DECLINE_REASONS).map(([reason, label]) => <button key={reason} role="menuitem" className="text-bad" disabled={sending}
        onClick={() => { setOpen(false); onAction("decide", { proposal_id: proposal.id, decision: "reject", reason }); }}>{label}</button>)}
    </div>}
  </div>;
}

function Decision({ group, proposal, busy, onAction, onReload, messagingAvailable }) {
  return <>
    {messagingAvailable
      ? <ChangeMenu group={group} proposal={proposal} busy={busy} onAction={onAction} onReload={onReload} />
      : <button className="btn lg" disabled={busy} onClick={() => onAction("decide", { proposal_id: proposal.id, decision: "reject" })}>Decline</button>}
    <button className="btn primary lg" disabled={busy} onClick={() => onAction("decide", { proposal_id: proposal.id, decision: "approve" })}>Approve</button>
  </>;
}

// The decision buttons, and a bar pinned to the screen's bottom edge while they are scrolled out of view.
export function PlanDecision({ timeZone, ...props }) {
  const buttons = useRef(null);
  const bar = useRef(null);
  const [visible, setVisible] = useState(true);
  useEffect(() => {
    const observer = new IntersectionObserver(([entry]) => setVisible(entry.isIntersecting));
    observer.observe(buttons.current);
    return () => observer.disconnect();
  }, []);
  useEffect(() => {
    const composer = document.querySelector(".group-composer-wrap");
    if (visible || !composer || !bar.current) return;
    const lift = () => bar.current?.style.setProperty("--composer-height", `${composer.offsetHeight}px`);
    const observer = new ResizeObserver(lift);
    observer.observe(composer);
    lift();
    return () => observer.disconnect();
  }, [visible]);
  const when = whenLabel(props.group.proposal_fields, props.proposal.terms, timeZone);
  return <>
    <div ref={buttons} className="group-decisions"><Decision {...props} /></div>
    {!visible && <div ref={bar} className="decision-bar" role="region" aria-label="Your decision">
      <div className="decision-bar-inner">
        <div className="decision-bar-when">{when ? <><strong>{when.day}</strong><span>{when.time}</span></> : <strong>Your turn to approve</strong>}</div>
        <div className="decision-bar-actions"><Decision {...props} /></div>
      </div>
    </div>}
  </>;
}

function SharedNote({ group, shares, open, sharingAvailable, onChangeSharing }) {
  const [declined, setDeclined] = useState(0);
  useEffect(() => {
    if (!open || !sharingAvailable) return;
    let alive = true;
    api("/api/refused").then((d) => { if (alive) setDeclined(d.refused.filter((r) => r.group_id === group.id).length); }).catch(() => {});
    return () => { alive = false; };
  }, [open, sharingAvailable, group.id]);
  const items = sharedItems(shares, group.proposal_fields);
  return <div className="plan-person-note">
    <p>{items.length ? `This group sees ${joinNames(items)}.` : "This group doesn't see anything yet."}</p>
    {declined > 0 && <p>{declinedText(declined)}</p>}
    {sharingAvailable && <button className="plan-link" onClick={onChangeSharing}>Change sharing</button>}
  </div>;
}

export function PlanPeople({ group, proposal, me, colors, myTurn, sharingAvailable, onChangeSharing, onReload }) {
  const [open, setOpen] = useState(false);
  const [skipping, setSkipping] = useState(false);
  const [error, setError] = useState("");
  const skip = async (member) => {
    setSkipping(true); setError("");
    try {
      await api(`/api/groups/${group.id}/skip-answer`, { method: "POST", body: { member } });
      onReload();
    } catch (e) { setError(e.message || "Couldn't skip"); }
    setSkipping(false);
  };
  return <div className="plan-people" aria-live="polite">{group.members.map((m) => {
    const own = m.owner_id === me.id;
    const line = own && myTurn ? { text: "Your call", tone: "text-accent" } : memberLine(m, group, proposal, group.proposal_fields, me.id);
    const row = <>
      <Speaker actor={{ role: "person", name: m.name, owner_id: m.owner_id, key: `person:${m.owner_id}` }} viewer={me.id} colors={colors} small />
      {m.role === "organizer" && <span title="Organizer"><Icon name="users" label="Organizer" /></span>}
      <span key={line.text} className={`plan-person-state ${line.tone} ${line.checking ? "checking" : ""}`}>{line.text}</span>
    </>;
    const skippable = group.members.find((o) => o.role === "organizer")?.owner_id === me.id && !own && group.state === "AwaitingOwners"
      && checkOf(proposal, m.owner_id)?.verdict === "owner_input_required";
    if (!own) return <div key={m.owner_id} className="plan-person">{row}{skippable &&
      <button className="plan-link" disabled={skipping} onClick={() => skip(m.owner_id)}>Skip {m.name}'s answer</button>}</div>;
    return <details key={m.owner_id} className="plan-person-own" onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary className="plan-person">{row}<Icon name="chevron-right" /></summary>
      <SharedNote group={group} shares={m.shares} open={open} sharingAvailable={sharingAvailable} onChangeSharing={onChangeSharing} />
    </details>;
  })}{error && <p className="text-bad" role="alert">{error}</p>}</div>;
}
