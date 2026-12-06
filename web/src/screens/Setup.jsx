import { useState } from "react";
import { api } from "../api.js";
import { Icon } from "../icons.jsx";
import { useApp } from "../context.js";
import { isConnected } from "../nav.js";
import { DAY_NAMES, STEP_ORDER, currentStep, missingLine, repeatText, sharingLine } from "../setup.js";
import { Avatar } from "../components/controls.jsx";
import { ConfirmCard } from "../components/decisions.jsx";
import { Link, navigate, usePath } from "../navigation.jsx";
import { usePoll, useSetup } from "../hooks.js";
import { Result } from "./Chat.jsx";
import { SharingDefaults } from "./Rules.jsx";
import "./Setup.css";

const SECTIONS = [
  ["Calendar", (item) => item.kind === "event"],
  ["Must-haves", (item) => item.kind === "rule" && item.rule.kind === "hard"],
  ["Preferences", (item) => item.kind === "rule" && item.rule.kind === "soft"],
  ["Notes", (item) => item.kind === "note"],
];

export function SetupCard() {
  const { data } = usePoll("/api/setup/status", 20);
  if (!data?.missing.length) return null;
  return <Link to="/setup" className="banner setup-card">{missingLine(data.missing)}<Icon name="chevron-right" /></Link>;
}

function Head({ title, hint }) {
  return <div className="setup-head"><h1>{title}</h1>{hint && <p className="muted">{hint}</p>}</div>;
}

function TextStep({ step, update, next }) {
  const [text, setText] = useState(step.answer ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const run = async (path, body) => {
    setBusy(true);
    setError("");
    try {
      update(await api(path, { method: "POST", body, timeoutMs: 15000 }));
      next();
    } catch (err) {
      setError(err.message);
      setBusy(false);
    }
  };
  const send = (event) => {
    event.preventDefault();
    if (!text.trim() || busy) return;
    if (text.trim() === step.answer && !step.error) next();
    else run(`/api/setup/steps/${step.id}/answer`, { text: text.trim() });
  };
  return <form className="setup-step" onSubmit={send}>
    <Head title={step.question} hint={step.hint} />
    <textarea className="textarea" rows={6} maxLength={2000} aria-label={step.question} value={text} disabled={busy} autoFocus
      onChange={(event) => setText(event.target.value)} />
    {busy && <div className="progress" role="status" aria-label="Saving your answer" />}
    {(error || step.error) && <p role="alert" className="small text-bad">{error || step.error}</p>}
    <div className="setup-actions">
      <button type="button" className="btn" disabled={busy} onClick={() => run(`/api/setup/steps/${step.id}/skip`)}>Skip</button>
      <button className="btn primary" disabled={!text.trim() || busy}>Continue</button>
    </div>
  </form>;
}

function SharingStep({ next }) {
  const { domains } = useApp();
  const rules = usePoll("/api/rules", 0);
  return <div className="setup-step">
    <Head title="What can new groups see about you?" hint="You can change this for each group later." />
    {rules.data && domains && <div className="rules-page">
      <SharingDefaults sharing={rules.data.sharing} domains={domains} onRefresh={rules.reload} />
    </div>}
    <div className="setup-actions"><button className="btn primary" onClick={next}>Continue</button></div>
  </div>;
}

function FriendsStep({ next }) {
  const friends = usePoll("/api/friends", 5);
  const [username, setUsername] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const add = async (event) => {
    event.preventDefault();
    if (!username.trim() || busy) return;
    setBusy(true);
    setError("");
    try {
      await api("/api/friends/requests", { method: "POST", body: { username: username.trim() } });
      setUsername("");
      await friends.reload();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };
  const people = [...(friends.data?.friends ?? []).map((p) => [p, ""]), ...(friends.data?.outgoing ?? []).map((p) => [p, "Request sent"])];
  return <div className="setup-step">
    <Head title="Add friends" />
    <form className="setup-add" onSubmit={add}>
      <input className="input" aria-label="Username" placeholder="Username" autoCapitalize="none" spellCheck={false} maxLength={64}
        value={username} disabled={busy} onChange={(event) => { setUsername(event.target.value); setError(""); }} />
      <button className="btn" disabled={!username.trim() || busy}>Add</button>
    </form>
    {error && <p role="alert" className="small text-bad">{error}</p>}
    {people.length > 0 && <div className="list">
      {people.map(([person, state]) => <div key={person.id} className="item">
        <Avatar name={person.name} /><span className="grow">{person.name}</span><span className="small muted">{state}</span>
      </div>)}
    </div>}
    <div className="setup-actions"><button className="btn primary" onClick={next}>Continue</button></div>
  </div>;
}

function EventForm({ item, onSave, busy }) {
  const [value, setValue] = useState({ summary: item.summary, days: item.days, start_time: item.start_time, end_time: item.end_time, until: item.until ?? "" });
  const set = (key) => (event) => setValue({ ...value, [key]: event.target.value });
  const toggle = (day) => setValue({ ...value, days: value.days.includes(day) ? value.days.filter((d) => d !== day) : [...value.days, day] });
  return <form className="setup-form" onSubmit={(event) => { event.preventDefault(); onSave({ ...value, until: value.until || null }); }}>
    <input className="input" aria-label="Title" value={value.summary} maxLength={200} onChange={set("summary")} required />
    <div className="setup-days" role="group" aria-label="Days">
      {Object.entries(DAY_NAMES).map(([code, name]) => <button key={code} type="button" className="chip" aria-pressed={value.days.includes(code)} onClick={() => toggle(code)}>{name}</button>)}
    </div>
    <div className="setup-times">
      <label className="field"><span>Starts</span><input className="input" type="time" value={value.start_time} onChange={set("start_time")} required /></label>
      <label className="field"><span>Ends</span><input className="input" type="time" value={value.end_time} onChange={set("end_time")} required /></label>
      <label className="field"><span>Last day (optional)</span><input className="input" type="date" value={value.until} onChange={set("until")} /></label>
    </div>
    <FormActions busy={busy} valid={value.days.length > 0} />
  </form>;
}

function RuleForm({ item, onSave, busy }) {
  const [value, setValue] = useState({ text: item.rule.text, scope: item.rule.scope ?? "" });
  return <form className="setup-form" onSubmit={(event) => { event.preventDefault(); onSave(value); }}>
    <textarea className="textarea" aria-label="Rule" rows={2} maxLength={2000} value={value.text} onChange={(event) => setValue({ ...value, text: event.target.value })} required />
    <input className="input" aria-label="Applies to" placeholder="All plans" maxLength={500} value={value.scope} onChange={(event) => setValue({ ...value, scope: event.target.value })} />
    <FormActions busy={busy} valid={value.text.trim().length > 0} />
  </form>;
}

function NoteForm({ item, onSave, busy }) {
  const [value, setValue] = useState({ title: item.title, content: item.content });
  return <form className="setup-form" onSubmit={(event) => { event.preventDefault(); onSave(value); }}>
    <input className="input" aria-label="Title" maxLength={200} value={value.title} onChange={(event) => setValue({ ...value, title: event.target.value })} required />
    <textarea className="textarea" aria-label="Note" rows={4} value={value.content} onChange={(event) => setValue({ ...value, content: event.target.value })} required />
    <FormActions busy={busy} valid={value.title.trim() && value.content.trim()} />
  </form>;
}

function FormActions({ busy, valid }) {
  return <div className="setup-actions"><button className="btn primary" disabled={busy || !valid}>Done</button></div>;
}

function Item({ item, reload, update }) {
  const { home, reloadHome, domains } = useApp();
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const call = async (path, options) => {
    setBusy(true);
    setError("");
    try {
      update(await api(path, options));
      return true;
    } catch (err) {
      setError(err.message);
      return false;
    } finally {
      setBusy(false);
    }
  };
  const save = async (body) => { if (await call(`/api/setup/items/${item.id}`, { method: "PUT", body })) setEditing(false); };
  if (item.state === "saved") return <div className="setup-row"><Result change={item.result} compact /></div>;
  if (item.state === "waiting") {
    const confirmation = home?.confirmations?.find((c) => c.thread_id === item.thread_id);
    return confirmation ? <ConfirmCard item={confirmation} domains={domains} onDone={() => Promise.all([reload(), reloadHome()])} />
      : <div className="setup-row"><span className="grow">{item.rule.text}</span><span className="small muted">Needs your OK</span></div>;
  }
  const Form = { event: EventForm, rule: RuleForm, note: NoteForm }[item.kind];
  const title = { event: item.summary, rule: item.rule?.text, note: item.title }[item.kind];
  const detail = item.kind === "event" ? repeatText(item)
    : item.kind === "rule" ? item.rule?.scope && `Applies to ${item.rule.scope}` : item.content;
  return <div className="setup-row">
    {editing ? <Form item={item} onSave={save} busy={busy} /> : <>
      <div className="grow setup-text">
        <div className="setup-title">{title}</div>
        {detail && <div className="setup-detail">{detail}</div>}
        {item.state === "failed" && <div className="setup-detail text-bad">Not saved: {item.result.error}</div>}
        {error && <div role="alert" className="setup-detail text-bad">{error}</div>}
      </div>
      <button className="btn ghost" disabled={busy} onClick={() => setEditing(true)}>Edit</button>
      <button className="btn ghost" disabled={busy} onClick={() => call(`/api/setup/items/${item.id}`, { method: "DELETE" })}>Remove</button>
    </>}
  </div>;
}

function ReviewStep({ data, reload, update, next, go }) {
  const rules = usePoll("/api/rules", 0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const pending = data.steps.some((step) => step.pending);
  const failed = data.steps.filter((step) => step.error);
  const open = data.items.some((item) => item.state === "proposed" || item.state === "failed");
  const save = async () => {
    setBusy(true);
    setError("");
    try {
      update(await api("/api/setup/save", { method: "POST", body: { revision: data.revision }, timeoutMs: 120000 }));
    } catch (err) {
      setError(err.message);
      if (err.status === 409) await reload();
    } finally {
      setBusy(false);
    }
  };
  const retry = async (step) => {
    setBusy(true);
    setError("");
    try {
      update(await api(`/api/setup/steps/${step.id}/answer`, { method: "POST", body: { text: step.answer }, timeoutMs: 15000 }));
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };
  if (pending || failed.length) return <div className="setup-step">
    <Head title={pending ? "Preparing your review" : "Check your answers"}
      hint={pending ? "You can review your records when your answers are ready." : "Retry an answer, edit it, or skip the question."} />
    {pending && <div className="progress" role="status" aria-label="Preparing your records" />}
    {failed.map((step) => <div className="setup-row" key={step.id}>
      <div className="grow"><div>{step.question}</div><p className="small text-bad">{step.error}</p></div>
      <button className="btn" disabled={busy} onClick={() => retry(step)}>Try again</button>
      <button className="btn ghost" disabled={busy} onClick={() => go(step.id)}>Edit answer</button>
    </div>)}
    {error && <p role="alert" className="small text-bad">{error}</p>}
  </div>;
  return <div className="setup-step">
    <Head title={data.items.length ? "Check before saving" : "Nothing to review"}
      hint={data.items.length ? "Edit anything, then save." : "Go back to answer a question, or finish here."} />
    {SECTIONS.map(([name, belongs]) => {
      const items = data.items.filter(belongs);
      return items.length > 0 && <section key={name} className="setup-section">
        <h2>{name}</h2>
        <div className="setup-rows">{items.map((item) => <Item key={item.id} item={item} reload={reload} update={update} />)}</div>
      </section>;
    })}
    {rules.data && <div className="setup-row">
      <span className="grow">{sharingLine(rules.data.sharing)}</span>
      <button className="btn ghost" onClick={() => go("sharing")}>Change</button>
    </div>}
    {error && <p role="alert" className="small text-bad">{error}</p>}
    {busy && <div className="progress" role="status" aria-label="Saving" />}
    <div className="setup-actions">
      {open ? <button className="btn primary" disabled={busy} onClick={save}>Save</button>
        : <button className="btn primary" onClick={next}>Continue</button>}
    </div>
  </div>;
}

function DoneStep() {
  return <div className="setup-step">
    <Head title="You're set up" />
    <div className="setup-actions"><button className="btn primary" onClick={() => navigate("/")}>Done</button></div>
  </div>;
}

// After connecting an agent there is no routine or rules to set up here: only friends, then done.
const CONNECTED_STEPS = ["friends", "done"];

function ConnectedSetup() {
  const path = usePath();
  const requested = new URLSearchParams(path.split("?")[1] ?? "").get("step");
  const id = requested === "done" ? "done" : "friends";
  const index = CONNECTED_STEPS.indexOf(id);
  return <div className="setup">
    <div className="setup-top">
      {index > 0 ? <button className="btn ghost" onClick={() => navigate("/setup?step=friends")}><Icon name="chevron-left" />Back</button> : <span />}
      {id !== "done" && <Link to="/" className="btn ghost">Skip for now</Link>}
    </div>
    {id === "friends" ? <FriendsStep next={() => navigate("/setup?step=done")} /> : <DoneStep />}
    <p className="small muted">{index + 1} of {CONNECTED_STEPS.length}</p>
  </div>;
}

export function SetupPage() {
  const { me } = useApp();
  return isConnected(me) ? <ConnectedSetup /> : <HostedSetup />;
}

function HostedSetup() {
  const path = usePath();
  const { data, error, reload, update } = useSetup();
  if (error && !data) return <div className="setup">
    <p role="alert" className="text-bad">{error}</p><button className="btn" onClick={reload}>Try again</button>
  </div>;
  if (!data) return <div className="setup"><div className="progress" role="status" aria-label="Loading" /></div>;
  const id = currentStep(new URLSearchParams(path.split("?")[1] ?? "").get("step"), data.steps);
  const index = STEP_ORDER.indexOf(id);
  const go = (to) => navigate(`/setup?step=${to}`);
  const props = { data, reload, update, go, next: () => go(STEP_ORDER[index + 1]) };
  const question = data.steps.find((s) => s.id === id);
  return <div className="setup">
    {error && <p role="alert" className="small text-bad">{error}</p>}
    <div className="setup-top">
      {index > 0 ? <button className="btn ghost" onClick={() => go(STEP_ORDER[index - 1])}><Icon name="chevron-left" />Back</button> : <span />}
      {id !== "done" && <Link to="/" className="btn ghost">Skip for now</Link>}
    </div>
    {question ? <TextStep key={id} step={question} {...props} />
      : id === "sharing" ? <SharingStep {...props} />
      : id === "friends" ? <FriendsStep {...props} />
      : id === "review" ? <ReviewStep {...props} />
      : <DoneStep />}
    <p className="small muted">{index + 1} of {STEP_ORDER.length}</p>
  </div>;
}
