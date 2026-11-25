import { useEffect, useRef, useState } from "react";
import { api } from "../api.js";
import { groupTitle } from "../conversation.js";
import { askedText, humanize, relativeTime, ruleText } from "../format.js";
import { Icon } from "../icons.jsx";
import { useApp } from "../main.jsx";
import { Result } from "./Chat.jsx";
import { Link, RuleReview, Status, Switch, TypeIcon, usePoll } from "../ui.jsx";

const OPS = { number: ["<=", ">=", "<", ">", "==", "!="], enum: ["==", "!=", "in", "not_in"], string: ["==", "!=", "in", "not_in"] };
const WORDS = { "<=": "at most", ">=": "at least", "<": "less than", ">": "more than", "==": "is", "!=": "is not", in: "is one of", not_in: "is not one of" };
const errorText = (error) => error.body?.change?.error ?? error.message;
const scopeOf = (rule) => rule.domain ?? "global";

function RuleEditor({ domains, scope, initial, revision, onCancel, onSaved }) {
  const [domainId, setDomainId] = useState(initial ? scopeOf(initial) : scope === "all" ? "" : scope);
  const [kind, setKind] = useState(initial?.kind ?? "hard");
  const [field, setField] = useState(initial?.field ?? "");
  const [op, setOp] = useState(initial?.op ?? "");
  const [value, setValue] = useState(initial?.value ?? "");
  const [text, setText] = useState(initial?.text ?? "");
  const [basedOn] = useState(revision);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const domain = domains.find((d) => d.id === domainId);
  const fields = domain?.proposal_fields.filter((f) => OPS[f.type]) ?? [];
  const selected = fields.find((f) => f.name === field);
  const operator = selected ? op || OPS[selected.type][0] : "";
  const multiple = operator === "in" || operator === "not_in";
  const needsReview = kind === "hard" || initial?.kind === "hard";
  const validValue = selected?.type === "number" ? value !== "" && Number.isFinite(Number(value))
    : multiple ? Array.isArray(value) && value.length > 0 && value.every((v) => String(v).trim())
      : String(value).trim().length > 0;
  const valid = domainId && (selected ? validValue : text.trim());
  const makeRule = () => {
    const rule = { ...(initial ? { id: initial.id } : {}), kind, ...(domain ? { domain: domain.id } : {}) };
    if (selected) {
      Object.assign(rule, { field, op: operator, value: selected.type === "number" ? Number(value) : value });
      rule.text = ruleText(rule, domain.proposal_fields);
    } else rule.text = text.trim();
    return rule;
  };
  const changeField = (name) => { setField(name); setOp(""); setValue(""); setError(""); };
  const changeOperator = (next) => {
    setOp(next);
    setValue(next === "in" || next === "not_in" ? (Array.isArray(value) ? value : value === "" ? [] : [value])
      : Array.isArray(value) ? value[0] ?? "" : value);
  };
  const save = async (event) => {
    event.preventDefault();
    if (!valid || busy) return;
    setBusy(true);
    setError("");
    try {
      const result = await api("/api/rules", { method: "POST", body: { rule: makeRule(), revision: basedOn } });
      if (!result.change.saved && !result.change.pending) throw new Error(result.change.error || "Rule was not saved");
      await onSaved(result.change.pending ? "Awaiting confirmation" : "Preference saved", result.change.pending ? "warn" : "ok");
    } catch (err) { setError(errorText(err)); setBusy(false); }
  };
  return <form className="rules-editor" onSubmit={save}>
    <div className="rules-section-head"><h2>{initial ? "Edit rule" : "New rule"}</h2>
      <button type="button" className="btn ghost icon-only" aria-label="Close rule editor" disabled={busy} onClick={onCancel}><Icon name="x" /></button>
    </div>
    <div className="rules-editor-top">
      <label className="field"><span>Applies to</span><select className="select" aria-label="Applies to" value={domainId} disabled={busy || Boolean(initial)}
        onChange={(e) => { setDomainId(e.target.value); changeField(""); }}>
        <option value="" disabled>Group type</option>{domains.map((d) => <option key={d.id} value={d.id}>{d.title}</option>)}
        <option value="global">Every type</option>
      </select></label>
      <div className="field"><span>Priority</span><div className="segmented" role="group" aria-label="Rule priority">
        <button type="button" aria-pressed={kind === "hard"} disabled={busy} onClick={() => setKind("hard")}>Must-have</button>
        <button type="button" aria-pressed={kind === "soft"} disabled={busy} onClick={() => setKind("soft")}>Preference</button>
      </div></div>
    </div>
    {fields.length > 0 && <label className="field"><span>Condition</span>
      <select className="select" aria-label="Rule field" value={field} disabled={busy} onChange={(e) => changeField(e.target.value)}>
        <option value="">In your words</option>{fields.map((f) => <option key={f.name} value={f.name}>{f.label}</option>)}
      </select>
    </label>}
    {selected ? <div className="rules-condition-editor">
      <select className="select" aria-label="Condition" value={operator} disabled={busy} onChange={(e) => changeOperator(e.target.value)}>
        {OPS[selected.type].map((o) => <option key={o} value={o}>{WORDS[o]}</option>)}
      </select>
      {selected.type === "enum" ? multiple ? <div className="rules-choice-list" role="group" aria-label={selected.label}>
        {selected.values.map((v) => <button key={v} type="button" className="chip" disabled={busy} aria-pressed={Array.isArray(value) && value.includes(v)}
          onClick={() => setValue((old) => old.includes(v) ? old.filter((x) => x !== v) : [...old, v])}>{humanize(v)}</button>)}
      </div> : <select className="select" aria-label="Value" value={value} disabled={busy} onChange={(e) => setValue(e.target.value)}>
        <option value="" disabled>Choose</option>{selected.values.map((v) => <option key={v} value={v}>{humanize(v)}</option>)}
      </select> : <div className={selected.unit === "usd" ? "money" : ""}>
        {selected.unit === "usd" && <span>$</span>}
        <input className="input" aria-label="Value" type={selected.type === "number" ? "number" : "text"} step="any"
          value={Array.isArray(value) ? value.join(", ") : value} disabled={busy}
          onChange={(e) => setValue(multiple ? e.target.value.split(",").map((v) => v.trim()) : e.target.value)} />
      </div>}
    </div> : <textarea className="textarea" aria-label="Rule" placeholder="Rule" value={text} rows={3} disabled={busy} onChange={(e) => setText(e.target.value)} />}
    {selected && validValue && <div className="rules-condition-preview"><Icon name={kind === "hard" ? "lock" : "list-checks"} /><span>{ruleText(makeRule(), domain.proposal_fields)}</span></div>}
    {error && <div className="rules-error" role="alert">{error}<button type="button" className="btn" onClick={onCancel}>Close</button></div>}
    <div className="rules-editor-actions"><button type="button" className="btn" disabled={busy} onClick={onCancel}>Cancel</button>
      <button className="btn primary" disabled={!valid || busy}>{busy ? "Saving" : needsReview ? "Review rule" : "Save preference"}</button>
    </div>
  </form>;
}

function NaturalRule({ onDone }) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [reply, setReply] = useState(null);
  const [error, setError] = useState("");
  const send = async (event) => {
    event.preventDefault();
    if (!text.trim() || busy) return;
    setBusy(true); setError("");
    try {
      const result = await api("/api/chat", { method: "POST", body: { message: text.trim() } });
      setReply(result); setText(""); await onDone();
    } catch (err) { setError(errorText(err)); }
    finally { setBusy(false); }
  };
  return <div className="rules-natural">
    <form className="group-composer" onSubmit={send}>
      <textarea className="textarea" rows={1} aria-label="Rule in your words" placeholder="Add or change a rule" maxLength={2000} value={text} disabled={busy} onChange={(e) => setText(e.target.value)} />
      <button className="btn primary icon-only lg" aria-label="Save rule in your words" disabled={!text.trim() || busy}><Icon name="arrow-up" /></button>
    </form>
    {busy && <Status status={{ text: "Updating rules", tone: "" }} />}
    {error && <div className="rules-error" role="alert">{error}</div>}
    {reply?.text && <p className="small muted">{reply.text}</p>}
    {reply?.changes?.map((change, i) => <Result key={i} change={change} />)}
  </div>;
}

function RuleConfirmation({ item, domains, onDone, onError }) {
  const [busy, setBusy] = useState(false);
  const rule = item.preference ?? item.before;
  const domain = domains.find((d) => d.id === rule.domain);
  const fields = domain?.proposal_fields;
  const priorityChanged = item.preference && item.before && item.preference.kind !== item.before.kind;
  const title = !item.preference ? "Remove must-have" : priorityChanged
    ? item.preference.kind === "hard" ? "Make must-have" : "Make preference"
    : item.before ? "Change must-have" : "Add must-have";
  const choose = async (choice) => {
    setBusy(true);
    try {
      const result = await api("/api/confirm/" + item.thread_id, { method: "POST", body: { choice } });
      const failure = result.changes?.find((c) => c.error);
      if (failure) onError(failure.error);
      await onDone(failure ? "" : choice === "confirm" ? "Rule saved" : "Cancelled", "ok");
    } catch (err) { onError(errorText(err)); }
    finally { setBusy(false); }
  };
  return <div className="rules-confirmation">
    <div className="rules-section-head"><span className="row small muted"><Icon name="lock" />{title}</span><Status status={{ text: "Confirm", tone: "warn" }} /></div>
    <span className="small muted">{domain?.title ?? "Every type"}</span>
    <RuleReview preference={item.preference} before={item.before} fields={fields} conditionClass="rules-confirm-condition" beforeClass="rules-before" />
    <div className="rules-editor-actions"><button className="btn" disabled={busy} onClick={() => choose("cancel")}>Cancel</button>
      <button className="btn primary" disabled={busy} onClick={() => choose("confirm")}>Confirm</button></div>
  </div>;
}

function SharingDefaults({ sharing, domains, onRefresh }) {
  const [value, setValue] = useState(sharing);
  const [busy, setBusy] = useState(false);
  const [state, setState] = useState("");
  const [error, setError] = useState("");
  const saving = useRef(false);
  useEffect(() => { if (!saving.current) setValue(sharing); }, [sharing]);
  const byField = new Map();
  for (const domain of domains) for (const field of domain.proposal_fields.filter((f) => f.type === "number" || f.type === "enum")) {
    const existing = byField.get(field.name);
    byField.set(field.name, existing ? { ...existing, types: [...existing.types, domain.title] } : { ...field, types: [domain.title] });
  }
  const set = async (change) => {
    if (saving.current) return;
    saving.current = true;
    setBusy(true);
    setError("");
    setState("Saving");
    const next = { ...value, ...change };
    setValue(next);
    try {
      setValue(await api("/api/sharing", { method: "PUT", body: next }));
      setState("Saved");
      await onRefresh();
    } catch (err) {
      setError(errorText(err));
      setState("");
      try { setValue((await api("/api/rules")).sharing); } catch { setValue(sharing); }
    } finally { saving.current = false; setBusy(false); }
  };
  return <section className="rules-panel rules-sharing-defaults">
    <div className="rules-section-head"><div><h2>New groups</h2><span className="small muted">Default sharing</span></div>
      {state && <Status status={{ text: state, tone: busy ? "" : "ok" }} />}</div>
    <fieldset disabled={busy} className="rules-sharing-controls"><legend className="sr">Sharing with new groups</legend>
      <div className="rules-share-row"><Icon name="list-checks" /><span className="grow">Reasons</span><Switch label="Share reasons" checked={value.reasons} onChange={(v) => set({ reasons: v })} /></div>
      <div className="rules-share-row"><Icon name="calendar" /><span className="grow">Busy times</span><Switch label="Share busy times" checked={value.availability} onChange={(v) => set({ availability: v })} /></div>
      {[...byField.values()].map((f) => <div key={f.name} className="rules-share-row">
        <span className="rules-share-field"><span>Limit on {f.label.toLowerCase()}</span><span className="small muted">{f.types.join(" / ")}</span></span>
        <Switch label={"Share limit on " + f.label.toLowerCase()} checked={value.limits.includes(f.name)}
          onChange={(v) => set({ limits: v ? [...value.limits, f.name] : value.limits.filter((x) => x !== f.name) })} />
      </div>)}
    </fieldset>
    {error && <div className="rules-error" role="alert">{error}</div>}
  </section>;
}

export function RulesPage() {
  const { home, reloadHome, domains, me } = useApp();
  const { data, error: loadError, reload } = usePoll("/api/rules", 10);
  const refused = usePoll("/api/refused", 10);
  const [view, setView] = useState(() => new URLSearchParams(window.location.search).get("tab") === "sharing" ? "sharing" : "rules");
  const [selected, setSelected] = useState(() => new URLSearchParams(window.location.search).get("type") ?? "all");
  const [kind, setKind] = useState("all");
  const [editor, setEditor] = useState(null);
  const [busy, setBusy] = useState(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState(null);
  const [ruleTarget, setRuleTarget] = useState(() => ({ id: new URLSearchParams(window.location.search).get("rule") }));
  const focusPending = useRef(Boolean(ruleTarget.id));
  useEffect(() => {
    const followLink = () => {
      const query = new URLSearchParams(window.location.search);
      setSelected(query.get("type") ?? "all");
      setView(query.get("tab") === "sharing" ? "sharing" : "rules");
      setKind("all");
      setEditor(null);
      focusPending.current = Boolean(query.get("rule"));
      setRuleTarget({ id: query.get("rule") });
    };
    window.addEventListener("popstate", followLink);
    return () => window.removeEventListener("popstate", followLink);
  }, []);
  useEffect(() => {
    if (!focusPending.current || !ruleTarget.id) return;
    const row = document.getElementById(`rule-${ruleTarget.id}`);
    if (!row) return;
    focusPending.current = false;
    row.scrollIntoView({ block: "nearest" });
    row.focus({ preventScroll: true });
  }, [data, domains, ruleTarget, selected, kind, view]);
  if (!data || !domains) return <div className="rules-page"><div className="rules-section-head"><h1>Rules</h1></div>
    {loadError ? <div className="rules-error" role="alert">Could not load rules<button className="btn" onClick={reload}>Retry</button></div>
      : <Status status={{ text: "Loading rules", tone: "" }} />}</div>;
  const scopes = [{ key: "all", title: "All rules", icon: "list-checks" }, ...domains.map((d) => ({ key: d.id, title: d.title, icon: d.icon })),
    { key: "global", title: "Every type", icon: "list-checks" }];
  const active = scopes.find((s) => s.key === selected) ?? scopes[0];
  const inScope = (rule) => active.key === "all" || scopeOf(rule) === active.key;
  const relevant = data.preferences.filter(inScope);
  const visible = relevant.filter((rule) => kind === "all" || rule.kind === kind);
  const groups = scopes.slice(1).map((scope) => ({ ...scope, rules: visible.filter((rule) => scopeOf(rule) === scope.key) }))
    .filter((scope) => scope.rules.length > 0);
  const pending = (home?.confirmations ?? []).filter((item) => inScope(item.preference ?? item.before));
  const fields = domains.flatMap((d) => d.proposal_fields);
  const refresh = async (text = "", tone = "ok") => {
    if (text) setNotice({ text, tone });
    await Promise.all([reload(), reloadHome(), refused.reload()]);
  };
  const saved = async (text, tone) => { setEditor(null); await refresh(text, tone); };
  const remove = async (rule) => {
    setBusy(rule.id); setError(""); setNotice(null);
    try {
      const result = await api("/api/rules/" + rule.id + "?revision=" + data.revision, { method: "DELETE" });
      await refresh(result.change.pending ? "Awaiting confirmation" : "Preference removed", result.change.pending ? "warn" : "ok");
    } catch (err) { setError(errorText(err)); }
    finally { setBusy(null); }
  };
  const resume = async (groupId) => {
    setBusy(groupId); setError("");
    try { await api("/api/lockouts/" + groupId + "/reset", { method: "POST" }); await refresh("Sharing resumed"); }
    catch (err) { setError(errorText(err)); }
    finally { setBusy(null); }
  };
  return <div className="rules-page">
    <header className="rules-page-head"><div><h1 className="screen-title">Rules</h1><span className="small muted">{data.preferences.length} rules</span></div>
      <div className="segmented" role="group" aria-label="Rules view">
        <button aria-pressed={view === "rules"} onClick={() => setView("rules")}>Rules</button>
        <button aria-pressed={view === "sharing"} onClick={() => setView("sharing")}>Sharing</button>
      </div>
    </header>
    {(error || loadError) && <div className="rules-error" role="alert">{error || "Could not refresh rules"}<button className="btn" onClick={() => { setError(""); refresh(); }}>Retry</button></div>}
    {notice && <Status status={notice} />}
    {view === "rules" ? <div className="rules-workspace">
      <nav className="rules-type-nav" aria-label="Rule group type">{scopes.map((scope) => <button key={scope.key} type="button" aria-pressed={active.key === scope.key}
        onClick={() => { setSelected(scope.key); setEditor(null); setNotice(null); }}>
        <Icon name={scope.icon} /><span className="grow">{scope.title}</span><span className="rules-count">{scope.key === "all" ? data.preferences.length : data.preferences.filter((r) => scopeOf(r) === scope.key).length}</span>
      </button>)}</nav>
      <div className="rules-main">
        <div className="rules-section-head"><h2>{active.title}</h2><button className="btn primary" onClick={() => { setEditor({ initial: null }); setError(""); setNotice(null); }}><Icon name="plus" />New rule</button></div>
        <NaturalRule onDone={refresh} />
        {pending.length > 0 && <section className="rules-pending" aria-label="Pending rule confirmations">
          {pending.map((item) => <RuleConfirmation key={item.thread_id} item={item} domains={domains} onDone={refresh} onError={setError} />)}
        </section>}
        {editor && <RuleEditor key={editor.initial?.id ?? "new-" + active.key} domains={domains} scope={active.key} initial={editor.initial}
          revision={data.revision} onCancel={() => setEditor(null)} onSaved={saved} />}
        <div className="rules-filter-row"><div className="segmented" role="group" aria-label="Rule priority filter">
          {[["all", "All"], ["hard", "Must-have"], ["soft", "Preference"]].map(([id, title]) => <button key={id} aria-pressed={kind === id} onClick={() => setKind(id)}>{title}</button>)}
        </div><span className="small muted">{visible.length}</span></div>
        {groups.map((scope) => <section key={scope.key} className="rules-panel rules-rule-group">
          {active.key === "all" && <div className="rules-group-title"><TypeIcon icon={scope.icon} /><h3>{scope.title}</h3></div>}
          {scope.rules.map((rule) => { const domain = domains.find((d) => d.id === rule.domain); const condition = ruleText(rule, domain?.proposal_fields);
            return <div key={rule.id} id={`rule-${rule.id}`} tabIndex={-1} className={"rules-entry " + rule.kind + (ruleTarget.id === rule.id ? " rule-focused" : "")}>
              <span className="rules-priority"><span className={"dot " + (rule.kind === "hard" ? "accent" : "")} />{rule.kind === "hard" ? "Must-have" : "Preference"}</span>
              <div className="rules-entry-body"><div className="rules-entry-condition">{condition}</div>
                {rule.source === "inferred" && <span className="small muted">Inferred</span>}
              </div>
              <div className="rules-entry-actions"><button className="btn ghost" disabled={Boolean(busy)} aria-label={"Edit " + condition} onClick={() => setEditor({ initial: rule })}>Edit</button>
                <button className="btn ghost icon-only danger" disabled={Boolean(busy)} aria-label={"Remove " + condition} onClick={() => remove(rule)}><Icon name="trash" /></button></div>
            </div>;
          })}
        </section>)}
        {visible.length === 0 && <div className="rules-empty"><Icon name="list-checks" /><span>No {kind === "hard" ? "must-haves" : kind === "soft" ? "preferences" : "rules"}</span></div>}
      </div>
    </div> : <div className="rules-sharing-workspace">
      <SharingDefaults sharing={data.sharing} domains={domains} onRefresh={reload} />
      <div className="rules-sharing-groups">
        {(home?.lockouts ?? []).length > 0 && <section className="rules-panel"><div className="rules-section-head"><h2>Sharing paused</h2><Icon name="lock" /></div>
          {home.lockouts.map((group) => <div key={group.group_id} className="rules-existing-group"><Link to={"/groups/" + group.group_id} className="grow">{group.title}</Link>
            <button className="btn" disabled={Boolean(busy)} onClick={() => resume(group.group_id)}>Resume</button></div>)}
        </section>}
        <section className="rules-panel"><div className="rules-section-head"><h2>Existing groups</h2><span className="small muted">{home?.groups.length ?? 0}</span></div>
          {(home?.groups ?? []).map((group) => <Link key={group.id} to={"/groups/" + group.id} className="rules-existing-group">
            <TypeIcon icon={group.icon} /><span className="grow"><span>{groupTitle(group, me.id)}</span><span className="small muted">{group.domain_title}</span></span><Icon name="chevron-right" />
          </Link>)}
          {!home?.groups.length && <div className="rules-quiet-empty">No groups</div>}
        </section>
        <details className="rules-panel rules-blocked"><summary><Icon name="chevron-right" /><span className="grow">Blocked requests</span><span className="small muted">{refused.data?.refused.length ?? 0}</span></summary>
          {refused.error && <div className="rules-error" role="alert">Could not load blocked requests<button className="btn" onClick={refused.reload}>Retry</button></div>}
          {(refused.data?.refused ?? []).map((request, i) => { const group = home?.groups.find((g) => g.id === request.group_id);
            return <div key={request.at + "-" + i} className="rules-blocked-request"><div className="rules-section-head"><strong>{askedText(request.asked, fields)}</strong>
              <time title={new Date(request.at * 1000).toLocaleString("en-US", { timeZone: me.timezone })}>{relativeTime(request.at * 1000)}</time></div>
              {group && <Link to={"/groups/" + group.id} className="rules-request-group">{groupTitle(group, me.id)}<Icon name="chevron-right" /></Link>}
              <p>{request.reason}</p>
            </div>;
          })}
          {!refused.data?.refused.length && !refused.error && <div className="rules-quiet-empty">No blocked requests</div>}
        </details>
      </div>
    </div>}
  </div>;
}
