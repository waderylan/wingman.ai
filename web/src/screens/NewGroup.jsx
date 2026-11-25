import { useEffect, useMemo, useRef, useState } from "react";
import { api, fieldErrors } from "../api.js";
import { formatMoney, formatValue, humanize } from "../format.js";
import { Icon } from "../icons.jsx";
import { useApp } from "../main.jsx";
import { Avatar, TypeIcon, domainOf, navigate } from "../ui.jsx";
import { toLocalInput, zonedIso } from "../zoned.js";

const empty = { domain: "", title: "", values: {}, details: "", invitees: [] };

function missing(domain, form, users) {
  if (!domain || !form.title.trim() || !form.invitees.length) return true;
  if (form.invitees.some((i) => !users.some((u) => u.id === i))) return true;
  return domain.request_fields.some((f) => f.required && (form.values[f.name] == null || form.values[f.name] === ""
    || (Array.isArray(form.values[f.name]) && (!form.values[f.name].length || form.values[f.name].some((c) => !c.value?.trim() || c.price === "")))));
}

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
            <input className="input" aria-label={`Price ${i + 1}`} inputMode="decimal" value={r.price}
              onChange={(e) => set(i, "price", e.target.value === "" ? "" : Number(e.target.value) || 0)} />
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

function Chips({ options, value = [], onChange }) {
  const toggle = (o) => onChange(value.includes(o) ? value.filter((v) => v !== o) : [...value, o]);
  return (
    <div className="row" style={{ flexWrap: "wrap" }}>
      {options.map((o) => <button key={o} type="button" className="chip" aria-pressed={value.includes(o)} onClick={() => toggle(o)}>{humanize(o)}</button>)}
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

function RequestField({ field, domain, value, onChange, timeZone, error }) {
  const target = domain.proposal_fields.find((p) => p.name === field.choices_for);
  let control;
  if (field.type === "list" && field.prices) control = <PriceList label={field.label} value={value} onChange={onChange} />;
  else if (field.type === "list") control = <Chips options={target.values} value={value} onChange={onChange} />;
  else if (field.type === "datetime") {
    control = <input className={`input ${error ? "invalid" : ""}`} type="datetime-local" aria-label={field.label} value={toLocalInput(value, timeZone)}
      onChange={(e) => onChange(zonedIso(e.target.value, timeZone))} />;
  } else if (field.type === "number") {
    const input = <input className={`input ${error ? "invalid" : ""}`} type="number" aria-label={field.label} min={field.minimum} max={field.maximum}
      step={field.unit === "minutes" ? 15 : 1} value={value ?? ""} onChange={(e) => onChange(e.target.value === "" ? undefined : Number(e.target.value))} />;
    control = field.unit === "usd" ? <div className="money"><span>$</span>{input}</div> : input;
  } else {
    control = <input className={`input ${error ? "invalid" : ""}`} aria-label={field.label} value={value ?? ""} onChange={(e) => onChange(e.target.value)} />;
  }
  const unit = field.unit === "minutes" ? " · minutes" : "";
  return (
    <div className="field" role={field.type === "list" ? "group" : undefined}
      aria-labelledby={field.type === "list" ? `request-${field.name}` : undefined}>
      <span id={`request-${field.name}`}>{field.label}{unit}{!field.required && <span className="faint" style={{ fontWeight: 400 }}> · optional</span>}</span>
      {control}
      {error && <span className="error">{error}</span>}
    </div>
  );
}

function RequestForm({ domains, users, form, setForm, errors, me, editing }) {
  const domain = domainOf(domains, form.domain);
  const setValue = (name, v) => setForm({ ...form, values: { ...form.values, [name]: v } });
  const datetimes = domain?.request_fields.filter((f) => f.type === "datetime") ?? [];
  return (
    <div className="stack" style={{ gap: 20 }}>
      {!editing && (
        <div className="types" role="group" aria-label="Type">
          {domains.map((d) => (
            <button key={d.id} type="button" className="type" aria-pressed={form.domain === d.id}
              onClick={() => setForm({ ...form, domain: d.id, values: form.domain === d.id ? form.values : {} })}>
              <TypeIcon icon={d.icon} />{d.title}
            </button>
          ))}
        </div>
      )}
      {domain && (
        <>
          <label className="field"><span>Title</span>
            <input className={`input ${errors.title ? "invalid" : ""}`} maxLength={80} value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} />
          </label>
          <div className="grid2">
            {datetimes.map((f) => <RequestField key={f.name} field={f} domain={domain} value={form.values[f.name]} timeZone={me.timezone}
              error={errors[f.name]} onChange={(v) => setValue(f.name, v)} />)}
          </div>
          {domain.request_fields.filter((f) => f.type !== "datetime").map((f) => (
            <RequestField key={f.name} field={f} domain={domain} value={form.values[f.name]} timeZone={me.timezone}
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

function Preview({ request, domains, users }) {
  const domain = domainOf(domains, request?.domain);
  if (!request || !domain) return <div className="preview"><span className="muted small">No request yet</span></div>;
  const rows = domain.request_fields.filter((f) => request.values[f.name] != null).map((f) => {
    const v = request.values[f.name];
    const target = domain.proposal_fields.find((p) => p.name === f.choices_for);
    const value = Array.isArray(v) ? v.map((c) => (typeof c === "object" ? `${c.value} · ${formatMoney(c.price)}` : formatValue(target, c))).join(", ")
      : f.type === "datetime" ? formatValue(f, v) : f.unit === "usd" ? formatMoney(v) : String(v);
    return [f.label, value];
  });
  return (
    <div className="preview card card-pad">
      <div className="row"><TypeIcon icon={domain.icon} /><div className="grow"><div style={{ fontWeight: 600 }}>{request.title}</div><div className="small muted">{domain.title}</div></div></div>
      <dl className="plan">
        {rows.map(([label, value]) => <div key={label} style={{ display: "contents" }}><dt>{label}</dt><dd>{value}</dd></div>)}
        <div style={{ display: "contents" }}><dt>People</dt><dd>{request.invitees.map((i) => users.find((u) => u.id === i)?.name ?? i).join(", ")}</dd></div>
        {request.details && <div style={{ display: "contents" }}><dt>Details</dt><dd>{request.details}</dd></div>}
      </dl>
    </div>
  );
}

function IntakeChat({ draft, setDraft, domains, users, onReview }) {
  const [text, setText] = useState("");
  const [working, setWorking] = useState(false);
  const end = useRef(null);
  useEffect(() => { end.current?.scrollIntoView({ block: "end" }); }, [draft.turns.length, working]);
  const send = async () => {
    const message = text.trim();
    if (!message || working) return;
    setText("");
    setDraft({ ...draft, turns: [...draft.turns, { role: "owner", text: message }] });
    setWorking(true);
    try {
      const reply = await api("/api/intake", { method: "POST", body: { message, draft_id: draft.id } });
      setDraft((d) => ({ id: reply.draft_id, request: reply.request ?? d.request,
        turns: [...d.turns, { role: "reply", text: reply.reply }] }));
    } finally {
      setWorking(false);
    }
  };
  return (
    <div className="intake">
      <div className="chat-col">
        <div className="thread">
          {draft.turns.map((t, i) => <div key={i} className={t.role === "owner" ? "msg-owner" : "msg-reply"}>{t.text}</div>)}
          {working && <div className="working">Working…</div>}
          <div ref={end} />
        </div>
        <form className="composer" onSubmit={(e) => { e.preventDefault(); send(); }}>
          <textarea className="textarea" rows={1} placeholder="Message" aria-label="Message" value={text}
            onChange={(e) => setText(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } }} />
          <button className="btn primary icon-only lg" aria-label="Send" disabled={!text.trim() || working}><Icon name="arrow-up" /></button>
        </form>
      </div>
      <div className="stack" style={{ gap: 12 }}>
        <Preview request={draft.request} domains={domains} users={users} />
        <button className="btn primary" disabled={!draft.request} onClick={onReview}>Review</button>
      </div>
    </div>
  );
}

export function NewGroup() {
  const { me, domains, reloadHome } = useApp();
  const editId = useMemo(() => new URLSearchParams(window.location.search).get("edit"), []);
  const [mode, setMode] = useState("form");
  const [form, setForm] = useState(empty);
  const [users, setUsers] = useState([]);
  const [errors, setErrors] = useState({});
  const [busy, setBusy] = useState(false);
  const [draft, setDraft] = useState({ id: null, request: null, turns: [] });
  useEffect(() => {
    api("/api/users").then((d) => setUsers(d.users.filter((u) => u.id !== me.id))).catch(() => {});
    if (editId) {
      api(`/api/groups/${editId}`).then(({ group }) => setForm({
        domain: group.domain, title: group.request.title, values: group.request.values, details: group.request.details,
        invitees: group.members.filter((m) => m.owner_id !== me.id).map((m) => m.owner_id),
      }));
    }
  }, [editId, me.id]);
  if (!domains) return null;
  const domain = domainOf(domains, form.domain);
  const submit = async () => {
    setBusy(true);
    setErrors({});
    const body = { ...form, title: form.title.trim() };
    try {
      if (editId) {
        await api(`/api/groups/${editId}/retry`, { method: "POST", body });
        navigate(`/groups/${editId}`);
      } else {
        const created = await api("/api/groups", { method: "POST", body });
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
    setForm({ ...empty, ...draft.request });
    setMode("form");
  };
  const errorList = Object.entries(errors).filter(([k]) => !domain?.request_fields.some((f) => f.name === k) && !["title", "invitees"].includes(k));
  return (
    <div className="stack" style={{ gap: 20 }}>
      <div className="page-head" style={{ marginBottom: 0 }}>
        <button className="btn ghost icon-only" aria-label="Back" onClick={() => window.history.back()}><Icon name="chevron-left" /></button>
        <h1 className="grow screen-title">{editId ? "Edit request" : "New group"}</h1>
        {!editId && (
          <div className="segmented" role="group" aria-label="Mode">
            <button aria-pressed={mode === "form"} onClick={() => setMode("form")}>Form</button>
            <button aria-pressed={mode === "chat"} onClick={() => setMode("chat")}>Chat</button>
          </div>
        )}
      </div>
      {mode === "chat" ? <IntakeChat draft={draft} setDraft={setDraft} domains={domains} users={users} onReview={review} /> : (
        <>
          <RequestForm domains={domains} users={users} form={form} setForm={setForm} errors={errors} me={me} editing={Boolean(editId)} />
          {errorList.map(([k, v]) => <div key={k} className="small text-bad">{humanize(k)}: {v}</div>)}
          {domain && (
            <div className="row" style={{ justifyContent: "flex-end" }}>
              <button className="btn primary lg" disabled={busy || missing(domain, form, users)} onClick={submit}>
                {editId ? "Try again" : "Create"}
              </button>
            </div>
          )}
        </>
      )}
    </div>
  );
}
