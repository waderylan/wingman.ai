import { useEffect, useMemo, useRef, useState } from "react";
import { api, fieldErrors } from "../api.js";
import { formatValue, humanize } from "../format.js";
import { Icon } from "../icons.jsx";
import { inclusiveDate, requestBody, requestFieldApplies, requestMissing, setupReviewRows, withPeople } from "../intake.js";
import { useApp } from "../main.jsx";
import { completeStart, groupCreationOperation, mergeIntakeDraft, readStart, restoreIntakeComposer, seedInvitees, startDraftKey } from "../start.js";
import { frequentFriends, homeSuggestions } from "../suggest.js";
import { Avatar, FriendPicker, Link, domainOf, navigate, ResearchSources, WebSearchToggle, WorkingIndicator, useStartContext } from "../ui.jsx";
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

function FriendRow({ friends, loaded, chosen, onToggle, disabled }) {
  if (!loaded) return null;
  return friends.length
    ? <FriendPicker friends={friends} chosen={chosen} onToggle={onToggle} disabled={disabled} />
    : <p className="small muted friend-note"><Link className="text-accent" to="/friends">Add friends</Link> to invite them to plans.</p>;
}

function People({ users, value, onChange, invalid }) {
  const [text, setText] = useState("");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const matches = users.filter((u) => !value.includes(u.id) && text
    && (u.name.toLowerCase().startsWith(text.toLowerCase()) || u.id.startsWith(text.toLowerCase())));
  const add = (id) => { onChange([...value, id]); setText(""); setActive(0); };
  const onKey = (e) => {
    if (e.key === "Enter" || e.key === ",") {
      e.preventDefault();
      if (matches[active]) add(matches[active].id);
      else if (text.trim()) add(text.trim().toLowerCase());
    } else if (e.key === "Backspace" && !text && value.length) onChange(value.slice(0, -1));
    else if (e.key === "ArrowDown") setActive((a) => Math.min(a + 1, matches.length - 1));
    else if (e.key === "ArrowUp") setActive((a) => Math.max(a - 1, 0));
  };
  return (
    <div style={{ position: "relative" }}>
      <div className={`tokens ${invalid ? "invalid" : ""}`}>
        {value.map((id) => {
          const user = users.find((u) => u.id === id);
          return (
            <span key={id} className={`token ${user ? "" : "unknown"}`}>
              {user?.name ?? id}
              <button type="button" aria-label={`Remove ${user?.name ?? id}`} onClick={() => onChange(value.filter((v) => v !== id))}><Icon name="x" /></button>
            </span>
          );
        })}
        <input aria-label="People" value={text} onChange={(e) => { setText(e.target.value); setOpen(true); }}
          onKeyDown={onKey} onFocus={() => setOpen(true)} onBlur={() => setTimeout(() => setOpen(false), 120)} />
      </div>
      {open && matches.length > 0 && (
        <div className="suggest" role="listbox">
          {matches.map((u, i) => (
            <button type="button" key={u.id} role="option" aria-selected={i === active} onMouseDown={(e) => e.preventDefault()} onClick={() => add(u.id)}>
              <Avatar name={u.name} /><span className="grow">{u.name}</span><span className="small faint">{u.id}</span>
            </button>
          ))}
        </div>
      )}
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

function RequestForm({ domains, users, friends, loaded, form, setForm, errors, me, editing, toggleInvitee }) {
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
          {!editing && (
            <div className="field"><span>People</span>
              <FriendRow friends={friends} loaded={loaded} chosen={form.invitees} onToggle={toggleInvitee} />
              <People users={users} value={form.invitees} onChange={(v) => setForm({ ...form, invitees: v })} invalid={errors.invitees} />
              {errors.invitees && <span className="error">{errors.invitees}</span>}
            </div>
          )}
        </>
      )}
    </div>
  );
}

function Preview({ request, domains, users, me, dateOnly = [], editing, children }) {
  const domain = domainOf(domains, request?.domain);
  if (!request || !domain) return null;
  const rows = setupReviewRows(request, domain, me.timezone, dateOnly);
  const primaryFields = new Set(domain.request_fields.filter((field) => field.required || field.unit === "usd"
    || field.role === "duration" || domain.proposal_fields.find((term) => term.name === field.sets)?.type === "enum").map((field) => field.name));
  const primaryRows = rows.filter((row) => row.key === "when" || primaryFields.has(row.key));
  const extraRows = rows.filter((row) => row.key !== "when" && !primaryFields.has(row.key));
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
        {primaryRows.map(({ key, label, value }) => <div key={key}><dt>{label}</dt><dd>{value}</dd></div>)}
        {request.web_search && <div><dt>Web search</dt><dd>On</dd></div>}
      </dl>
      {request.details && <p className={`setup-review-description ${longDetails ? "abbreviated" : ""}`}>{request.details}</p>}
      {(extraRows.length > 0 || longDetails) && <details className="setup-review-details">
        <summary>More details<Icon name="chevron-right" /></summary>
        <dl className="setup-review-terms">
          {extraRows.map(({ key, label, value }) => <div key={key}><dt>{label}</dt><dd>{value}</dd></div>)}
          {longDetails && <div><dt>Details</dt><dd>{request.details}</dd></div>}
        </dl>
      </details>}
      <ResearchSources sources={request.research?.sources} timeZone={me.timezone} />
      {children}
    </article>
  );
}

function IntakeChat({ draft, setDraft, domains, users, friends, loaded, invitees, toggleInvitee, me, onSubmit, onEdit, editId, submitting, submitErrors, creationPending }) {
  const { home } = useApp();
  const context = useStartContext(me.id);
  const ideas = editId ? [] : homeSuggestions({ groups: home?.groups, users, events: context.events, me });
  const text = draft.composer ?? "";
  const setText = (value) => setDraft((current) => ({ ...current, composer: value }));
  const [working, setWorking] = useState(false);
  const sending = useRef(false);
  const [error, setError] = useState("");
  const end = useRef(null);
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
    setDraft({ ...draft, id: draftId, pending, autosend: null, composer: "", turns });
    setWorking(true);
    try {
      const reply = await api(editId ? `/api/groups/${editId}/intake` : "/api/intake", { method: "POST", timeoutMs: 60000, body: {
        ...pending, draft_id: draftId } });
      const next = setDraft((d) => ({ ...mergeIntakeDraft(d, reply, pending), pending: null,
        request_revision: reply.request_revision, research_revision: reply.research_revision,
        turns: [...d.turns.filter((t) => !(t.role !== "owner" && t.operation_id === pending.operation_id)),
          { role: "reply", text: reply.reply, sources: reply.sources ?? [], operation_id: pending.operation_id }] }));
      if (reply.action === "submit" && next.ready && !next.requestDirty) await onSubmit(next);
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
        {hasThread && <div className="thread" role="log" aria-live="polite" aria-relevant="additions" aria-label="Planning conversation">
          {draft.turns.map((t, i) => <div key={i} className={`setup-message ${t.role === "owner" ? "outgoing" : "incoming"}`}>
            <div className="message-bubble"><p>{t.text}</p></div>
            <ResearchSources sources={t.sources} timeZone={me.timezone} />
          </div>)}
          {working && <WorkingIndicator />}
          {error && <div role="alert" className="small text-bad">{error}</div>}
          {draft.ready && <Preview request={{ ...draft.request, web_search: Boolean(draft.web_search) }} domains={domains} users={users} me={me} dateOnly={draft.date_only} editing={Boolean(editId)}>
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
        {!editId && <FriendRow friends={friends} loaded={loaded} chosen={invitees} onToggle={toggleInvitee} disabled={working || submitting} />}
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
  const toggleInvitee = (id) => setForm({ ...form, invitees: form.invitees.includes(id)
    ? form.invitees.filter((invitee) => invitee !== id) : [...form.invitees, id] });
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
        const acknowledged = current.pending && reply.entries.some((entry) =>
          entry.role === "intake" && entry.operation_id === current.pending.operation_id) ? current.pending : null;
        return seedInvitees({ ...mergeIntakeDraft(current, reply, acknowledged), turns: reply.entries,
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
        const created = await api("/api/groups", { method: "POST", body: { ...operation.request, operation_id: operation.operation_id } });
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
      {starting ? <WorkingIndicator /> : mode === "chat" ? <IntakeChat draft={draft} setDraft={setDraft} domains={domains} users={users} friends={friends} loaded={loaded} invitees={form.invitees} toggleInvitee={toggleInvitee} me={me} onSubmit={submit} onEdit={() => setMode("form")} editId={editId} submitting={busy} submitErrors={errors} creationPending={creationPending} /> : (
        <>
          <RequestForm domains={domains} users={users} friends={friends} loaded={loaded} toggleInvitee={toggleInvitee} form={form} setForm={setForm} errors={errors} me={me} editing={Boolean(editId)} />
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
