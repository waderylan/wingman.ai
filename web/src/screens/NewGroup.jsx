import { useEffect, useMemo, useRef, useState } from "react";
import { api, fieldErrors } from "../api.js";
import { formatValue, humanize } from "../format.js";
import { Icon } from "../icons.jsx";
import { inclusiveDate, requestBody, requestFieldApplies, requestMissing, setupReviewRows, withPeople } from "../intake.js";
import { useApp } from "../context.js";
import { isConnected } from "../nav.js";
import { completeStart, editPeople, groupCreationBody, groupCreationOperation, mergeIntakeDraft, readStart, restoreIntakeComposer, seedInvitees, startDraftKey } from "../start.js";
import { frequentFriends, homeSuggestions } from "../suggest.js";
import { Avatar, ToLine, WorkingIndicator } from "../components/controls.jsx";
import { Link, navigate } from "../navigation.jsx";
import { domainOf } from "../format.js";
import { ResearchSources, SetupMessage, WebSearchToggle } from "../components/research.jsx";
import { TurnDetails } from "../components/inspector.jsx";
import { useStartContext } from "../hooks.js";
import { toLocalInput, zonedIso } from "../zoned.js";

const empty = { domain: "", title: "", values: {}, details: "", invitees: [] };

function PriceList({ value = [], onChange, label }) {
  const rows = value.length ? value : [{ value: "", price: "" }];
  const set = (i, key, v) => onChange(rows.map((r, j) => (j === i ? { ...r, [key]: v } : r)));
  return (
    <div className="stack" style={{ gap: 6 }}>
      {rows.map((r, i) => (
        <div key={i} className="choice-row">
          <input className="input" aria-label={`${label} ${i + 1}`} placeholder="Name" value={r.value}
            onChange={(e) => set(i, "value", e.target.value)} />
          <div className="money"><span>$</span>
            <input className="input" aria-label={`Price ${i + 1}`} type="number" min="0" step="0.01" placeholder="Unknown" value={r.price ?? ""}
              onChange={(e) => set(i, "price", e.target.value === "" ? null : Number(e.target.value))} />
          </div>
          <button type="button" className="btn ghost icon-only" aria-label="Remove" onClick={() => onChange(rows.filter((_, j) => j !== i))}>
            <Icon name="x" />
          </button>
        </div>
      ))}
      <div><button type="button" className="btn ghost" onClick={() => onChange([...rows, { value: "", price: "" }])}><Icon name="plus" />Add</button></div>
    </div>
  );
}

function RequestField({ field, value, onChange, timeZone, error, dateOnly }) {
  let control;
  if (field.type === "list" && field.prices) control = <PriceList label={field.label} value={value} onChange={onChange} />;
  else if (field.type === "enum") control = <select className="input" aria-label={field.label} value={value ?? ""} onChange={(e) => onChange(e.target.value || undefined)}>
    <option value=""></option>
    {field.values.map((option) => <option key={option} value={option}>{formatValue(field, option, timeZone)}</option>)}
  </select>;
  else if (field.type === "datetime") {
    const latest = field.role === "window_latest";
    control = <input className={`input ${error ? "invalid" : ""}`} type={dateOnly ? "date" : "datetime-local"} aria-label={field.label}
      value={dateOnly ? inclusiveDate(value, timeZone, latest) : toLocalInput(value, timeZone)}
      onChange={(e) => {
        let input = e.target.value;
        if (dateOnly && input) {
          if (latest) input = new Date(new Date(`${input}T12:00:00Z`).getTime() + 86400000).toISOString().slice(0, 10);
          input += "T00:00";
        }
        onChange(input ? zonedIso(input, timeZone) : undefined);
      }} />;
  } else if (field.type === "number") {
    const input = <input className={`input ${error ? "invalid" : ""}`} type="number" aria-label={field.label} min={field.minimum} max={field.maximum}
      step={field.unit === "minutes" ? 15 : 1} placeholder={field.unit === "usd" && field.sets ? "Unknown" : undefined}
      value={value ?? ""} onChange={(e) => onChange(e.target.value === "" ? undefined : Number(e.target.value))} />;
    control = field.unit === "usd" ? <div className="money"><span>$</span>{input}</div> : input;
  } else {
    control = <input className={`input ${error ? "invalid" : ""}`} aria-label={field.label} value={value ?? ""} onChange={(e) => onChange(e.target.value)} />;
  }
  const unit = field.unit === "minutes" ? " (minutes)" : "";
  const zone = field.type === "datetime" && !dateOnly ? new Intl.DateTimeFormat("en-US", {
    timeZone, timeZoneName: "short",
  }).formatToParts(value ? new Date(value) : new Date()).find((part) => part.type === "timeZoneName")?.value : "";
  return (
    <div className="field" role={field.type === "list" ? "group" : undefined}
      aria-labelledby={field.type === "list" ? `request-${field.name}` : undefined}>
      <span id={`request-${field.name}`}>{field.label}{unit}{zone && <span className="muted"> ({zone})</span>}{!field.required && <span className="field-optional">Optional</span>}</span>
      {control}
      {error && <span className="error">{error}</span>}
    </div>
  );
}

function RequestForm({ domains, form, setForm, errors, me, people }) {
  const domain = domainOf(domains, form.domain);
  const setValue = (name, value) => {
    const values = { ...form.values, [name]: value };
    for (const field of domain.request_fields) if (!requestFieldApplies(field, domain.proposal_fields, values)) delete values[field.name];
    setForm({ ...form, values });
  };
  const datetimes = domain?.request_fields.filter((f) => f.type === "datetime") ?? [];
  return (
    <div className="stack" style={{ gap: 20 }}>
      {domain && (
        <>
          <div className="field">
            {people}
            {errors.invitees && <span className="error">{errors.invitees}</span>}
          </div>
          <label className="field"><span>Title</span>
            <input className={`input ${errors.title ? "invalid" : ""}`} maxLength={80} value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} />
          </label>
          <div className="grid2">
            {datetimes.map((f) => <RequestField key={f.name} field={f} value={form.values[f.name]} timeZone={me.timezone}
              error={errors[f.name]} dateOnly={form.date_only?.includes(f.name)} onChange={(v) => setValue(f.name, v)} />)}
          </div>
          {domain.request_fields.filter((f) => f.type !== "datetime" && requestFieldApplies(f, domain.proposal_fields, form.values)).map((f) => (
            <RequestField key={f.name} field={f} value={form.values[f.name]} timeZone={me.timezone}
              error={errors[f.name]} onChange={(v) => setValue(f.name, v)} />
          ))}
          <div className="toggle-row"><span className="grow">Web search</span>
            <WebSearchToggle on={Boolean(form.web_search)} onChange={(web_search) => setForm({ ...form, web_search })} />
          </div>
          <label className="field"><span>Details<span className="field-optional">Optional</span></span>
            <textarea className="textarea" maxLength={1000} value={form.details} onChange={(e) => setForm({ ...form, details: e.target.value })} />
          </label>
        </>
      )}
    </div>
  );
}

// Optional facts that apply and are still empty: the card offers each as an Add button, except the one a question just asked about.
function openFields(request, domain, followUp) {
  const empty = (value) => value == null || value === "" || (Array.isArray(value) && !value.length);
  const fields = domain.request_fields.filter((f) => !f.required && f.type !== "datetime" && empty(request.values[f.name])
    && requestFieldApplies(f, domain.proposal_fields, request.values));
  return [...fields, ...(request.details ? [] : [{ name: "details", label: "Details", type: "string" }])]
    .filter((f) => f.name !== followUp);
}

function Preview({ request, domains, users, me, dateOnly = [], editing, followUp, onAdd, children }) {
  const domain = domainOf(domains, request?.domain);
  const [adding, setAdding] = useState(null);
  if (!request || !domain) return null;
  const open = onAdd && !editing ? openFields(request, domain, followUp) : [];
  const field = adding && [...domain.request_fields, { name: "details", label: "Details", type: "string" }].find((f) => f.name === adding);
  const rows = setupReviewRows(request, domain, me.timezone, dateOnly);
  const longDetails = request.details?.length > 160;
  const people = [me, ...(request.invitees ?? []).map((id) => users.find((user) => user.id === id)).filter(Boolean)];
  return (
    <article className="setup-review card card-pad" aria-label="Group setup">
      <div className="setup-review-heading"><h2>{request.title || domain.title}</h2>
        <span className="small muted">{editing ? "Ready to apply" : "Ready to set up"}</span></div>
      <ul className="setup-review-people" aria-label="People">
        {people.map((person) => <li key={person.id}><Avatar name={person.name} /><span>{person.id === me.id ? "You" : person.name}</span></li>)}
      </ul>
      <dl className="setup-review-terms">
        {rows.map(({ key, label, value }) => <div key={key}><dt>{label}</dt><dd>{value}</dd></div>)}
        {request.web_search && <div><dt>Web search</dt><dd>On</dd></div>}
      </dl>
      {request.details && <p className={`setup-review-description ${longDetails ? "abbreviated" : ""}`}>{request.details}</p>}
      {longDetails && <details className="setup-review-details">
        <summary>More details<Icon name="chevron-right" /></summary>
        <dl className="setup-review-terms"><div><dt>Details</dt><dd>{request.details}</dd></div></dl>
      </details>}
      {field ? <div className="setup-review-add-field">
          <RequestField field={field} value={field.name === "details" ? request.details : request.values[field.name]} timeZone={me.timezone}
            onChange={(value) => onAdd(field.name, value)} />
          <button type="button" className="btn ghost" onClick={() => setAdding(null)}>Done</button>
        </div>
        : open.length > 0 && <div className="setup-review-add">
          {open.map((f) => <button key={f.name} type="button" className="chip" onClick={() => setAdding(f.name)}>
            <Icon name="plus" />Add {f.label.toLowerCase()}</button>)}
        </div>}
      <ResearchSources sources={request.research?.sources} timeZone={me.timezone} />
      {children}
    </article>
  );
}

function IntakeChat({ draft, setDraft, draftRef, domains, users, people, isComplete, me, onSubmit, onEdit, editId, submitting, submitErrors, creationPending }) {
  const { home } = useApp();
  const context = useStartContext(me.id, !isConnected(me));
  const ideas = editId ? [] : homeSuggestions({ groups: home?.groups, users, events: context.events, me });
  const text = draft.composer ?? "";
  const setText = (value) => setDraft((current) => ({ ...current, composer: value }));
  const [working, setWorking] = useState(false);
  const sending = useRef(false);
  const [error, setError] = useState("");
  const end = useRef(null);
  const addFact = (name, value) => setDraft((current) => {
    const request = name === "details" ? { ...current.request, details: value ?? "" }
      : { ...current.request, values: Object.fromEntries(Object.entries({ ...current.request.values, [name]: value }).filter(([, v]) => v !== undefined && v !== "")) };
    return { ...current, request, requestDirty: true, ready: !requestMissing(domainOf(domains, request.domain), request, users) };
  });
  const hasThread = draft.turns.length > 0 || draft.ready || working || error;
  const started = draft.turns.some((t) => t.role === "owner");
  useEffect(() => { end.current?.scrollIntoView({ block: "end" }); }, [draft.turns.length, working, draft.ready]);
  const send = async (initial) => {
    const message = initial?.message ?? text.trim();
    if (!message.trim() || sending.current || submitting) return;
    sending.current = true;
    setText("");
    setError("");
    const draftId = draft.id ?? crypto.randomUUID().replaceAll("-", "");
    const operation = draft.pending?.message === message ? draft.pending : initial ?? { message, operation_id: crypto.randomUUID() };
    const pending = Object.hasOwn(operation, "request") ? operation
      : { ...operation, request: draft.request ?? null, date_only: draft.date_only ?? [], web_search: Boolean(draft.web_search) };
    const turns = draft.turns.some((t) => t.role === "owner" && t.operation_id === pending.operation_id)
      ? draft.turns : [...draft.turns, { role: "owner", text: message, operation_id: pending.operation_id }];
    // People edits made while this message is out are kept over the reply's changes to the same people.
    setDraft((d) => ({ ...d, id: draftId, pending, autosend: null, composer: "", turns,
      peopleEdits: pending === d.pending ? d.peopleEdits : {} }));
    setWorking(pending.operation_id);
    try {
      const reply = await api(editId ? `/api/groups/${editId}/intake` : "/api/intake", { method: "POST", timeoutMs: 120000, body: {
        ...pending, draft_id: draftId } });
      // A submit confirms the setup the model saw, so people changed meanwhile wait for the person to confirm.
      const touched = Object.keys(draftRef.current.peopleEdits ?? {}).length > 0;
      const next = setDraft((d) => ({ ...mergeIntakeDraft(d, reply, pending, isComplete), pending: null,
        request_revision: reply.request_revision, research_revision: reply.research_revision, followUp: reply.follow_up ?? null,
        turns: [...d.turns.filter((t) => !(t.role !== "owner" && t.operation_id === pending.operation_id)),
          { role: "reply", text: reply.reply, parts: reply.parts, sources: reply.sources ?? [], operation_id: pending.operation_id }] }));
      if (reply.action === "submit" && next.ready && !next.requestDirty && !touched) await onSubmit(next);
    } catch (e) {
      setError(e.message);
      setDraft((current) => restoreIntakeComposer(current, message));
    } finally {
      setWorking(false);
      sending.current = false;
    }
  };
  useEffect(() => { if (draft.autosend) send(draft.autosend); }, [draft.autosend]);
  return (
    <div className={`intake without-draft ${hasThread ? "" : "empty-intake"}`}>
      <div className="chat-col">
        {people}
        {hasThread && <div className="thread" role="log" aria-live="polite" aria-relevant="additions" aria-label="Planning conversation">
          {draft.turns.map((t, i) => <SetupMessage key={i} turn={t} timeZone={me.timezone}>
            {me.inspect && t.role !== "owner" && <TurnDetails operationId={t.operation_id} draftId={draft.id} />}
          </SetupMessage>)}
          {working && <WorkingIndicator poll={`/api/progress/${working}`} />}
          {error && <div role="alert" className="small text-bad">{error}</div>}
          {draft.ready && <Preview request={{ ...draft.request, web_search: Boolean(draft.web_search) }} domains={domains} users={users} me={me} dateOnly={draft.date_only} editing={Boolean(editId)}
            followUp={draft.followUp} onAdd={working || submitting || creationPending ? null : addFact}>
            {!creationPending && Object.entries(submitErrors).map(([field, text]) => <p key={field} role="alert" className="small text-bad">{text}</p>)}
            {!creationPending && <div className="setup-review-actions">
              <button className="btn primary lg" disabled={working || submitting || Boolean(editId && draft.request_revision == null) || requestMissing(domainOf(domains, draft.request?.domain), draft.request, users)} onClick={() => onSubmit()}>
                {submitting ? editId ? "Applying…" : "Setting up…" : editId ? "Apply changes" : draft.createdGroup ? "Set up another group" : "Set up group"}
              </button>
              <button className="btn ghost lg" disabled={working || submitting} onClick={onEdit}>Edit details</button>
            </div>}
          </Preview>}
          <div ref={end} />
        </div>}
        {!hasThread && <div className="intake-empty">
          <h2>{editId ? "What should change?" : "What are you planning?"}</h2>
          {ideas.length > 0 && <div className="intake-ideas">{ideas.map((idea, i) => <button key={idea.key} type="button" className={`intake-idea g${(i * 2 + 1) % 6}`}
            onClick={() => send({ message: idea.message, operation_id: crypto.randomUUID() })}>
            <span className="intake-idea-lead">{idea.lead}</span><span>{idea.title}</span>
          </button>)}</div>}
        </div>}
        <form className="composer" onSubmit={(e) => { e.preventDefault(); send(); }}>
          <textarea className="textarea" rows={1} placeholder={started || editId ? "Message" : "Plan anything…"} aria-label="Message" value={text}
            onChange={(e) => setText(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); send(); } }} />
          <WebSearchToggle on={Boolean(draft.web_search)} disabled={working || submitting}
            onChange={(web_search) => setDraft((current) => ({ ...current, web_search }))} />
          <button className="btn primary icon-only lg" aria-label="Send" disabled={!text.trim() || working || submitting}><Icon name="arrow-up" /></button>
        </form>
      </div>
    </div>
  );
}

export function NewGroup() {
  const { me, domains, home, reloadHome } = useApp();
  const editId = useMemo(() => new URLSearchParams(window.location.search).get("edit"), []);
  const startToken = useMemo(() => new URLSearchParams(window.location.search).get("start"), []);
  const start = useMemo(() => {
    const value = !editId && readStart(me.id, startToken);
    return value?.completed ? null : value;
  }, [editId, me.id, startToken]);
  const [starting, setStarting] = useState(Boolean(start && !start.completed));
  const [mode, setMode] = useState("chat");
  const [users, setUsers] = useState([]);
  const [loaded, setLoaded] = useState(false);
  const [errors, setErrors] = useState({});
  const [busy, setBusy] = useState(false);
  const submitting = useRef(false);
  const draftKey = start ? startDraftKey(me.id, startToken) : `group-draft:${me.id}`;
  const [draft, setDraftState] = useState(() => {
    try { if (editId) return { id: null, request: null, turns: [], ready: false, missing: [], date_only: [] }; return JSON.parse(sessionStorage.getItem(draftKey)) ?? { id: null, request: null, turns: [], ready: false, missing: [], date_only: [] }; }
    catch { return { id: null, request: null, turns: [], ready: false, missing: [], date_only: [] }; }
  });
  const draftRef = useRef(draft);
  const setDraft = (next) => {
    const value = typeof next === "function" ? next(draftRef.current) : next;
    draftRef.current = value;
    setDraftState(value);
    return value;
  };
  const form = { ...empty, ...draft.request, domain: domains?.[0]?.id ?? "", date_only: draft.date_only ?? [], web_search: Boolean(draft.web_search) };
  const friends = frequentFriends(home?.groups ?? [], users, me.id);
  const setForm = (next) => setDraft((current) => ({ ...current, request: next, requestDirty: true, web_search: next.web_search,
    date_only: next.date_only ?? current.date_only, ready: !requestMissing(domainOf(domains, next.domain), next, users) }));
  const isComplete = (request) => !requestMissing(domainOf(domains, request.domain), request, users);
  const editPerson = (change, id) => setDraft((current) => editPeople(current, change, id, domains[0].id, isComplete));
  const people = <ToLine friends={friends} people={users} chosen={form.invitees} loaded={loaded} readOnly={Boolean(editId)}
    framed={mode === "form"} onAdd={(id) => editPerson("add", id)} onRemove={(id) => editPerson("remove", id)} />;
  useEffect(() => {
    if (editId || start?.completed) return;
    try { sessionStorage.setItem(draftKey, JSON.stringify({ ...draft, updatedAt: Date.now() })); }
    catch { setErrors({ title: "Couldn't save the draft. Allow site data and try again." }); }
  }, [draft, draftKey, editId]);
  useEffect(() => {
    if (!start || start.completed || !domains) return;
    let alive = true;
    api("/api/intake/start", { method: "POST", timeoutMs: 15000, body: {
      starter: start.intent, draft_id: start.token, operation_id: start.operation_id,
    } }).then((reply) => {
      if (!alive) return;
      const answered = reply.entries.some((e) => e.role === "intake" && e.operation_id === start.operation_id);
      setDraft((current) => {
        const answer = current.pending && reply.entries.find((entry) =>
          entry.role === "intake" && entry.operation_id === current.pending.operation_id);
        const merged = mergeIntakeDraft(current, answer ? { ...reply, people_changes: answer.people_changes } : reply,
          answer ? current.pending : null, isComplete);
        return seedInvitees({ ...merged, turns: reply.entries,
          web_search: current.web_search ?? Boolean(start.web_search),
          autosend: start.message && !answered ? { message: start.message, operation_id: start.operation_id } : null },
        start.invitees ?? [], domains[0].id);
      });
      setStarting(false);
    }).catch((e) => { if (alive) { setErrors({ title: e.message }); setStarting(false); } });
    return () => { alive = false; };
  }, [start, Boolean(domains)]);
  useEffect(() => {
    api("/api/users").then((d) => setUsers((current) => withPeople(d.users.filter((u) => u.id !== me.id), current))).catch(() => {}).finally(() => setLoaded(true));
    if (editId) {
      api(`/api/groups/${editId}/intake`).then((reply) => { setUsers((current) => withPeople(current, reply.people)); setDraft({ web_search: Boolean(reply.request.web_search), id: reply.draft_id, request: reply.request, ready: reply.ready, turns: reply.entries ?? [], missing: reply.missing ?? [], date_only: reply.date_only ?? [], request_revision: reply.request_revision, research_revision: reply.research_revision }); }).catch((e) => setErrors({ title: e.message }));
    }
  }, [editId, me.id]);
  if (!domains) return null;
  const domain = domainOf(domains, form.domain);
  const submit = async (snapshot = draftRef.current) => {
    if (submitting.current) return;
    const original = !editId && snapshot.createOperation;
    if (original && !original.request) {
      setErrors({ title: "Check your groups before trying again. This browser no longer has the original setup." });
      return;
    }
    const currentForm = { ...empty, ...snapshot.request, domain: domains[0]?.id ?? "", date_only: snapshot.date_only ?? [],
      web_search: Boolean(snapshot.web_search) };
    const currentDomain = domainOf(domains, currentForm.domain);
    if ((!original && requestMissing(currentDomain, currentForm, users)) || (editId && snapshot.request_revision == null)) return;
    submitting.current = true;
    setBusy(true);
    setErrors({});
    const body = original?.request ?? requestBody(currentForm, currentDomain);
    try {
      if (editId) {
        await api(`/api/groups/${editId}/retry`, { method: "POST", body: { request: body, request_revision: snapshot.request_revision, research_revision: snapshot.research_revision } });
        navigate(`/groups/${editId}`);
      } else {
        const operation = groupCreationOperation(snapshot.createOperation, body);
        const saved = setDraft((current) => ({ ...current, createOperation: operation }));
        sessionStorage.setItem(draftKey, JSON.stringify(saved));
        const created = await api("/api/groups", { method: "POST", body: groupCreationBody(operation, snapshot.id) });
        try {
          const latest = draftRef.current;
          const latestBody = requestBody({ ...empty, ...latest.request, domain: currentForm.domain,
          web_search: Boolean(latest.web_search) }, currentDomain);
          if (JSON.stringify(latestBody) !== JSON.stringify(operation.request)) {
            const saved = setDraft({ ...latest, createOperation: null, createdGroup: { id: created.id, title: operation.request.title } });
            sessionStorage.setItem(draftKey, JSON.stringify(saved));
          } else {
            sessionStorage.removeItem(draftKey);
            if (start) completeStart(me.id, startToken);
          }
        } catch { /* A completed group remains reachable if browser cleanup is unavailable. */ }
        navigate(`/groups/${created.id}`);
      }
      reloadHome();
    } catch (e) {
      const found = fieldErrors(e);
      const storageError = ["QuotaExceededError", "SecurityError"].includes(e.name);
      setErrors(Object.keys(found).length ? found : { title: storageError ? "Couldn't save the draft. Allow site data and try again." : e.message });
      if (!editId && (e.status === 422 || (e.status === 400 && Object.keys(found).length))) {
        setDraft((current) => ({ ...current, createOperation: null }));
      }
    } finally {
      submitting.current = false;
      setBusy(false);
    }
  };
  const errorList = Object.entries(errors).filter(([k]) => !domain?.request_fields.some((f) => f.name === k) && !["title", "invitees"].includes(k));
  const creationPending = !editId && Boolean(draft.createOperation);
  return (
    <div className="stack" style={{ gap: 20 }}>
      <div className="page-head" style={{ marginBottom: 0 }}>
        <button className="btn ghost icon-only" aria-label="Back" onClick={() => window.history.back()}><Icon name="chevron-left" /></button>
        <h1 className="grow screen-title">{editId ? "Edit request" : "New plan"}</h1>
        {(
          <div className="segmented" role="group" aria-label="Mode">
            <button aria-pressed={mode === "chat"} disabled={busy} onClick={() => setMode("chat")}>Chat</button>
            <button aria-pressed={mode === "form"} disabled={busy} onClick={() => setMode("form")}>Form</button>
          </div>
        )}
      </div>
      {editId && form.title && <p className="small muted">{form.title}</p>}
      {creationPending && <div className="setup-recovery">
        <p role="status">{busy ? "Setting up your group…" : draft.createOperation.request ? `${draft.createOperation.request.title} may already be set up. Retry to open it.` : "Check your groups before trying again."}</p>
        <div className="setup-review-actions">
          {draft.createOperation.request ? <button className="btn primary lg" disabled={busy} onClick={() => submit()}>{busy ? "Checking setup…" : "Retry setup"}</button>
            : <Link to="/" className="btn primary lg">Check your groups</Link>}
          <button className="btn ghost lg" disabled={busy} onClick={() => setMode("form")}>Continue editing</button>
        </div>
        {Object.entries(errors).map(([field, text]) => <p key={field} role="alert" className="small text-bad">{text}</p>)}
      </div>}
      {draft.createdGroup && <p className="small"><Link className="text-accent" to={`/groups/${draft.createdGroup.id}`}>Open {draft.createdGroup.title}</Link>. Your later edits are still in the draft.</p>}
      {mode === "chat" && !creationPending && !draft.ready && errors.title && <div className="small text-bad" role="alert">{errors.title}</div>}
      {start && errors.title && !draft.turns.length && <button className="btn" onClick={() => window.location.reload()}>Retry</button>}
      {starting ? <WorkingIndicator /> : mode === "chat" ? <IntakeChat draft={draft} setDraft={setDraft} draftRef={draftRef} domains={domains} users={users} people={people} isComplete={isComplete} me={me} onSubmit={submit} onEdit={() => setMode("form")} editId={editId} submitting={busy} submitErrors={errors} creationPending={creationPending} /> : (
        <>
          <RequestForm domains={domains} form={form} setForm={setForm} errors={errors} me={me} people={people} />
          {errorList.map(([k, v]) => <div key={k} className="small text-bad">{humanize(k)}: {v}</div>)}
          {domain && !creationPending && (
            <div className="row" style={{ justifyContent: "flex-end" }}>
              <button className="btn primary lg" disabled={busy || (editId && draft.request_revision == null) || requestMissing(domain, form, users)} onClick={() => submit()}>
                {editId ? "Apply changes" : draft.createdGroup ? "Set up another group" : "Set up group"}
              </button>
            </div>
          )}
        </>
      )}
    </div>
  );
}
