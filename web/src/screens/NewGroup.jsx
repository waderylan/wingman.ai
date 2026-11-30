import { useEffect, useMemo, useRef, useState } from "react";
import { api, fieldErrors } from "../api.js";
import { formatMoney, formatValue, humanize } from "../format.js";
import { Icon } from "../icons.jsx";
import { choiceText, inclusiveDate, requestBody, requestFieldApplies, requestMissing } from "../intake.js";
import { useApp } from "../main.jsx";
import { completeStart, mergeIntakeDraft, readStart, startDraftKey } from "../start.js";
import { Avatar, Status, TypeIcon, domainOf, navigate, ResearchSources } from "../ui.jsx";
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
  const unit = field.unit === "minutes" ? " · minutes" : "";
  const zone = field.type === "datetime" && !dateOnly ? new Intl.DateTimeFormat("en-US", {
    timeZone, timeZoneName: "short",
  }).formatToParts(value ? new Date(value) : new Date()).find((part) => part.type === "timeZoneName")?.value : "";
  return (
    <div className="field" role={field.type === "list" ? "group" : undefined}
      aria-labelledby={field.type === "list" ? `request-${field.name}` : undefined}>
      <span id={`request-${field.name}`}>{field.label}{unit}{zone && <span className="muted"> · {zone}</span>}{!field.required && <span className="faint" style={{ fontWeight: 400 }}> · optional</span>}</span>
      {control}
      {error && <span className="error">{error}</span>}
    </div>
  );
}

function RequestForm({ domains, users, form, setForm, errors, me, editing }) {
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
          <label className="field"><span>Details <span className="faint" style={{ fontWeight: 400 }}>· optional</span></span>
            <textarea className="textarea" maxLength={1000} value={form.details} onChange={(e) => setForm({ ...form, details: e.target.value })} />
          </label>
          {!editing && (
            <div className="field"><span>People</span>
              <People users={users} value={form.invitees} onChange={(v) => setForm({ ...form, invitees: v })} invalid={errors.invitees} />
              {errors.invitees && <span className="error">{errors.invitees}</span>}
            </div>
          )}
        </>
      )}
    </div>
  );
}

function Preview({ request, domains, users, timeZone, dateOnly = [], ready }) {
  const domain = domainOf(domains, request?.domain);
  if (!request || !domain) return <div className="preview card card-pad"><h2>Draft request</h2><Status status={{ text: "Waiting for a plan", tone: "" }} /></div>;
  const rows = domain.request_fields.filter((f) => f.name in (request.values ?? {}) && requestFieldApplies(f, domain.proposal_fields, request.values)).map((f) => {
    const v = request.values[f.name];
    const target = domain.proposal_fields.find((p) => p.name === f.choices_for);
    const value = Array.isArray(v) ? v.map((c) => typeof c === "object" ? choiceText(c, formatMoney) : formatValue(target, c)).join(", ")
      : f.type === "datetime" ? dateOnly.includes(f.name) ? new Date(new Date(v).getTime() - (f.role === "window_latest" ? 1 : 0))
        .toLocaleDateString("en-US", { timeZone, weekday: "short", month: "short", day: "numeric" })
        : formatValue(f, v, timeZone) : v == null ? "Unknown" : formatValue(f, v, timeZone);
    return [f.label, value];
  });
  return (
    <div className="preview card card-pad">
      <div className="row"><TypeIcon icon={domain.icon} /><div className="grow"><div style={{ fontWeight: 600 }}>{request.title || domain.title}</div><div className="small muted">{domain.title}</div></div>
        <Status status={{ text: ready ? "Ready" : "Draft", tone: ready ? "ok" : "" }} /></div>
      <dl className="plan">
        {rows.map(([label, value]) => <div key={label} style={{ display: "contents" }}><dt>{label}</dt><dd>{value}</dd></div>)}
        <div style={{ display: "contents" }}><dt>People</dt><dd>{request.invitees?.map((i) => users.find((u) => u.id === i)?.name ?? i).join(", ") || "—"}</dd></div>
        {request.details && <div style={{ display: "contents" }}><dt>Details</dt><dd>{request.details}</dd></div>}
      </dl>
      <ResearchSources sources={request.research?.sources} timeZone={timeZone} />
    </div>
  );
}

function IntakeChat({ draft, setDraft, domains, users, me, onReview, editId }) {
  const text = draft.composer ?? "";
  const setText = (value) => setDraft((current) => ({ ...current, composer: value }));
  const [working, setWorking] = useState(false);
  const sending = useRef(false);
  const [error, setError] = useState("");
  const end = useRef(null);
  const hasFacts = Boolean(draft.request && (draft.request.domain || draft.request.title || draft.request.details
    || Object.keys(draft.request.values ?? {}).length || draft.request.invitees?.length));
  const hasThread = draft.turns.length > 0 || working || error;
  useEffect(() => { end.current?.scrollIntoView({ block: "end" }); }, [draft.turns.length, working]);
  const send = async (initial) => {
    const message = initial?.message ?? text.trim();
    if (!message.trim() || sending.current) return;
    sending.current = true;
    setText("");
    setError("");
    const draftId = draft.id ?? crypto.randomUUID().replaceAll("-", "");
    const operation = draft.pending?.message === message ? draft.pending : initial ?? { message, operation_id: crypto.randomUUID() };
    const pending = Object.hasOwn(operation, "request") ? operation
      : { ...operation, request: draft.request ?? null, date_only: draft.date_only ?? [] };
    const turns = draft.turns.some((t) => t.role === "owner" && t.operation_id === pending.operation_id)
      ? draft.turns : [...draft.turns, { role: "owner", text: message, operation_id: pending.operation_id }];
    setDraft({ ...draft, id: draftId, pending, autosend: null, composer: "", turns });
    setWorking(true);
    try {
      const reply = await api(editId ? `/api/groups/${editId}/intake` : "/api/intake", { method: "POST", body: {
        ...pending, draft_id: draftId } });
      setDraft((d) => ({ ...mergeIntakeDraft(d, reply, pending), pending: null,
        request_revision: reply.request_revision, research_revision: reply.research_revision,
        turns: [...d.turns.filter((t) => !(t.role !== "owner" && t.operation_id === pending.operation_id)),
          { role: "reply", text: reply.reply, sources: reply.sources ?? [], operation_id: pending.operation_id }] }));
    } catch (e) {
      setError(e.message);
      setText(message);
    } finally {
      setWorking(false);
      sending.current = false;
    }
  };
  useEffect(() => { if (draft.autosend) send(draft.autosend); }, [draft.autosend]);
  return (
    <div className={`intake ${hasFacts ? "has-draft" : "without-draft"} ${hasThread ? "" : "empty-intake"}`}>
      <div className="chat-col">
        {hasThread && <div className="thread" role="log" aria-live="polite" aria-relevant="additions" aria-label="Planning conversation">
          {draft.turns.map((t, i) => <div key={i} className={`setup-message ${t.role === "owner" ? "outgoing" : "incoming"}`}>
            <div className="message-bubble"><p>{t.text}</p></div>
            <ResearchSources sources={t.sources} timeZone={me.timezone} />
          </div>)}
          {working && <div role="status"><Status status={{ text: "Updating draft", tone: "" }} /></div>}
          {error && <div role="alert" className="small text-bad">{error}</div>}
          <div ref={end} />
        </div>}
        <form className="composer" onSubmit={(e) => { e.preventDefault(); send(); }}>
          <textarea className="textarea" rows={1} placeholder="Message" aria-label="Message" value={text}
            onChange={(e) => setText(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); send(); } }} />
          <button className="btn primary icon-only lg" aria-label="Send" disabled={!text.trim() || working}><Icon name="arrow-up" /></button>
        </form>
      </div>
      {hasFacts && <div className="stack" style={{ gap: 12 }}>
        <Preview request={draft.request} domains={domains} users={users} timeZone={me.timezone} dateOnly={draft.date_only} ready={draft.ready} />
        <button className="btn primary" disabled={working} onClick={onReview}>Review request</button>
      </div>}
    </div>
  );
}

export function NewGroup() {
  const { me, domains, reloadHome } = useApp();
  const editId = useMemo(() => new URLSearchParams(window.location.search).get("edit"), []);
  const startToken = useMemo(() => new URLSearchParams(window.location.search).get("start"), []);
  const start = useMemo(() => {
    const value = !editId && readStart(me.id, startToken);
    return value?.completed ? null : value;
  }, [editId, me.id, startToken]);
  const [starting, setStarting] = useState(Boolean(start && !start.completed));
  const [mode, setMode] = useState("chat");
  const [users, setUsers] = useState([]);
  const [errors, setErrors] = useState({});
  const [busy, setBusy] = useState(false);
  const draftKey = start ? startDraftKey(me.id, startToken) : `group-draft:${me.id}`;
  const [draft, setDraft] = useState(() => {
    try { if (editId) return { id: null, request: null, turns: [], ready: false, missing: [], date_only: [] }; return JSON.parse(sessionStorage.getItem(draftKey)) ?? { id: null, request: null, turns: [], ready: false, missing: [], date_only: [] }; }
    catch { return { id: null, request: null, turns: [], ready: false, missing: [], date_only: [] }; }
  });
  const form = { ...empty, ...draft.request, domain: domains?.[0]?.id ?? "", date_only: draft.date_only ?? [] };
  const setForm = (next) => setDraft((current) => ({ ...current, request: next, requestDirty: true,
    date_only: next.date_only ?? current.date_only, ready: !requestMissing(domainOf(domains, next.domain), next, users) }));
  useEffect(() => { if (!editId && !start?.completed) sessionStorage.setItem(draftKey, JSON.stringify({ ...draft, updatedAt: Date.now() })); }, [draft, draftKey, editId]);
  useEffect(() => {
    if (!start || start.completed) return;
    let alive = true;
    api("/api/intake/start", { method: "POST", body: {
      starter: start.intent, draft_id: start.token, operation_id: start.operation_id,
    } }).then((reply) => {
      if (!alive) return;
      const answered = reply.entries.some((e) => e.role === "intake" && e.operation_id === start.operation_id);
      setDraft((current) => {
        const acknowledged = current.pending && reply.entries.some((entry) =>
          entry.role === "intake" && entry.operation_id === current.pending.operation_id) ? current.pending : null;
        return { ...mergeIntakeDraft(current, reply, acknowledged), turns: reply.entries,
          autosend: start.message && !answered ? { message: start.message, operation_id: start.operation_id } : null };
      });
      setStarting(false);
    }).catch((e) => { if (alive) { setErrors({ title: e.message }); setStarting(false); } });
    return () => { alive = false; };
  }, [start]);
  useEffect(() => {
    api("/api/users").then((d) => setUsers(d.users.filter((u) => u.id !== me.id))).catch(() => {});
    if (editId) {
      api(`/api/groups/${editId}/intake`).then((reply) => setDraft({ id: reply.draft_id, request: reply.request, ready: reply.ready, turns: reply.entries ?? [], missing: reply.missing ?? [], date_only: reply.date_only ?? [], request_revision: reply.request_revision, research_revision: reply.research_revision })).catch((e) => setErrors({ title: e.message }));
    }
  }, [editId, me.id]);
  if (!domains) return null;
  const domain = domainOf(domains, form.domain);
  const submit = async () => {
    setBusy(true);
    setErrors({});
    const body = requestBody(form, domain);
    try {
      if (editId) {
        await api(`/api/groups/${editId}/retry`, { method: "POST", body: { request: body, request_revision: draft.request_revision, research_revision: draft.research_revision } });
        navigate(`/groups/${editId}`);
      } else {
        const created = await api("/api/groups", { method: "POST", body });
        sessionStorage.removeItem(draftKey);
        if (start) completeStart(me.id, startToken);
        navigate(`/groups/${created.id}`);
      }
      reloadHome();
    } catch (e) {
      const found = fieldErrors(e);
      setErrors(Object.keys(found).length ? found : { title: e.message });
      setBusy(false);
    }
  };
  const review = () => {
    setMode("form");
  };
  const errorList = Object.entries(errors).filter(([k]) => !domain?.request_fields.some((f) => f.name === k) && !["title", "invitees"].includes(k));
  return (
    <div className="stack" style={{ gap: 20 }}>
      <div className="page-head" style={{ marginBottom: 0 }}>
        <button className="btn ghost icon-only" aria-label="Back" onClick={() => window.history.back()}><Icon name="chevron-left" /></button>
        <h1 className="grow screen-title">{editId ? "Edit request" : "New group"}</h1>
        {(
          <div className="segmented" role="group" aria-label="Mode">
            <button aria-pressed={mode === "chat"} onClick={() => setMode("chat")}>Chat</button>
            <button aria-pressed={mode === "form"} onClick={() => setMode("form")}>Form</button>
          </div>
        )}
      </div>
      {editId && form.title && <p className="small muted">{form.title}</p>}
      {mode === "chat" && errors.title && <div className="small text-bad" role="alert">{errors.title}</div>}
      {start && errors.title && !draft.turns.length && <button className="btn" onClick={() => window.location.reload()}>Retry</button>}
      {starting ? <div role="status"><Status status={{ text: "Opening", tone: "" }} /></div> : mode === "chat" ? <IntakeChat draft={draft} setDraft={setDraft} domains={domains} users={users} me={me} onReview={review} editId={editId} /> : (
        <>
          <RequestForm domains={domains} users={users} form={form} setForm={setForm} errors={errors} me={me} editing={Boolean(editId)} />
          {errorList.map(([k, v]) => <div key={k} className="small text-bad">{humanize(k)}: {v}</div>)}
          {domain && (
            <div className="row" style={{ justifyContent: "flex-end" }}>
              <button className="btn primary lg" disabled={busy || (editId && draft.request_revision == null) || requestMissing(domain, form, users)} onClick={submit}>
                {editId ? "Apply changes" : "Create"}
              </button>
            </div>
          )}
        </>
      )}
    </div>
  );
}
