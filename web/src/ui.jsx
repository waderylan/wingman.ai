import { useCallback, useEffect, useId, useRef, useState } from "react";
import { api } from "./api.js";
import { avatarHue, changedRows, groupTone, PLAN_STEPS, planStep, ruleText, webSources, windowOf } from "./format.js";
import { Icon } from "./icons.jsx";
import { inspectRow } from "./inspect.js";

export function ResearchSources({ sources = [], timeZone }) {
  const safe = webSources(sources);
  if (!safe.length) return null;
  return <details className="research-sources" onToggle={(event) => {
    if (event.currentTarget.open) event.currentTarget.querySelector(".research-source-list")?.scrollIntoView({ block: "nearest" });
  }}>
    <summary aria-label="Web sources" title="Web sources"><Icon name="globe" /></summary>
    <div className="research-source-list">
      {safe.map((source, i) => <article key={i} className="research-source">
        <a href={source.url} target="_blank" rel="noopener noreferrer">{source.title || source.candidate || new URL(source.url).hostname}</a>
        {source.candidate && source.candidate !== source.title && <span className="small">{source.candidate}</span>}
        <div className="research-source-meta">
          <span>{new URL(source.url).hostname}</span>
          <span>{source.source_kind === "page" ? "Page excerpt" : source.source_kind === "search_snippet" ? "Search result" : "Source"}</span>
          {Number.isFinite(Date.parse(source.retrieved_at)) && <time dateTime={source.retrieved_at}>
            {new Date(source.retrieved_at).toLocaleString("en-US", { timeZone, dateStyle: "medium", timeStyle: "short" })}
          </time>}
        </div>
        {source.quote && <blockquote>{source.quote}</blockquote>}
        {source.price_quote && source.price_quote !== source.quote && <blockquote>{source.price_quote}</blockquote>}
      </article>)}
    </div>
  </details>;
}

// One setup chat message: the person's on the right, the reply on the left.
export function SetupMessage({ turn, timeZone, children }) {
  return (
    <div className={`setup-message ${turn.role === "owner" ? "outgoing" : "incoming"}`}>
      {(turn.parts ?? [turn.text]).map((part, i) => <div key={i} className="message-bubble"><p>{part}</p></div>)}
      <ResearchSources sources={turn.sources} timeZone={timeZone} />
      {children}
    </div>
  );
}

// The one web search switch, beside every message box.
export function WebSearchToggle({ on, onChange, disabled = false, hint }) {
  const label = hint ?? (on ? "Web search is on" : "Web search is off");
  return <button type="button" className="btn ghost icon-only search-toggle" aria-pressed={on} aria-label={label} title={label}
    disabled={disabled} onClick={() => onChange(!on)}><Icon name="globe" /></button>;
}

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
      <button className="btn" disabled={busy} onClick={() => submit("keep")}>Keep my preference</button>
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

// Routing: the path is the state; links push history entries.
export function navigate(path) {
  if (path === window.location.pathname + window.location.search) return;
  window.history.pushState(null, "", path);
  window.dispatchEvent(new PopStateEvent("popstate"));
}

export function usePath() {
  const [path, setPath] = useState(() => window.location.pathname + window.location.search);
  useEffect(() => {
    const update = () => setPath(window.location.pathname + window.location.search);
    window.addEventListener("popstate", update);
    return () => window.removeEventListener("popstate", update);
  }, []);
  return path;
}

export function Link({ to, children, ...props }) {
  return (
    <a href={to} {...props} onClick={(e) => {
      if (e.metaKey || e.ctrlKey || e.button !== 0) return;
      e.preventDefault();
      navigate(to);
    }}>{children}</a>
  );
}

// Reads `path` now and every `seconds` while the tab is visible; `reload` reads it again at once.
export function usePoll(path, seconds) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const alive = useRef(true);
  const reload = useCallback(async () => {
    if (!path) return;
    try {
      const value = await api(path);
      if (alive.current) { setData(value); setError(null); }
    } catch (e) {
      if (alive.current) setError(e);
    }
  }, [path]);
  useEffect(() => {
    alive.current = true;
    reload();
    const timer = seconds ? setInterval(() => document.visibilityState === "visible" && reload(), seconds * 1000) : null;
    return () => { alive.current = false; clearInterval(timer); };
  }, [reload, seconds]);
  return { data, error, reload };
}

// The owner's other users and next week of calendar events, for suggestions.
export function useStartContext(ownerId, calendar = true) {
  const [context, setContext] = useState({ users: [], events: [] });
  useEffect(() => {
    let alive = true;
    const start = new Date().toISOString();
    const end = new Date(Date.now() + 9 * 86400000).toISOString();
    Promise.all([
      api("/api/users").then((d) => d.users.filter((u) => u.id !== ownerId)).catch(() => []),
      calendar ? api(`/api/calendar?start=${encodeURIComponent(start)}&end=${encodeURIComponent(end)}`).then((d) => d.events ?? []).catch(() => []) : [],
    ]).then(([users, events]) => { if (alive) setContext({ users, events }); });
    return () => { alive = false; };
  }, [ownerId, calendar]);
  return context;
}

// Flips between light and dark and remembers the choice; until then the theme follows the system.
export function ThemeToggle() {
  const [theme, setTheme] = useState(document.documentElement.dataset.theme);
  useEffect(() => {
    const system = matchMedia("(prefers-color-scheme: dark)");
    const follow = () => {
      try { if (localStorage.getItem("theme")) return; } catch { /* Without storage the system theme applies. */ }
      document.documentElement.dataset.theme = system.matches ? "dark" : "light";
      setTheme(document.documentElement.dataset.theme);
    };
    system.addEventListener("change", follow);
    return () => system.removeEventListener("change", follow);
  }, []);
  const flip = () => {
    const next = theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    try { localStorage.setItem("theme", next); } catch { /* The choice lasts for this page only. */ }
    setTheme(next);
  };
  return <button className="btn ghost icon-only" aria-label={theme === "dark" ? "Use light theme" : "Use dark theme"} onClick={flip}>
    <Icon name={theme === "dark" ? "sun" : "moon"} />
  </button>;
}

// The four planning steps as a bar, with the current one named for screen readers.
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

export function Avatar({ name, size = "" }) {
  return (
    <span className={`avatar ${size}`} style={{ "--h": avatarHue(name) }} title={name}>
      {name.slice(0, 1).toUpperCase()}
    </span>
  );
}

export function Avatars({ names }) {
  return <span className="avatars">{names.map((n) => <Avatar key={n} name={n} />)}</span>;
}

// Who is invited: name tags plus a type-ahead over friends. A chosen person who is no longer a friend shows in the problem color so it can be removed.
export function ToLine({ label = "To", friends, people = friends, chosen, onAdd, onRemove, readOnly = false, loaded = true, framed = false }) {
  const [text, setText] = useState("");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const input = useRef(null);
  const id = useId();
  const query = text.trim().toLowerCase();
  const matches = friends.filter((f) => !chosen.includes(f.id)
    && (!query || f.name.toLowerCase().startsWith(query) || f.id.startsWith(query))).slice(0, 8);
  const shown = open && matches.length > 0;
  const nameOf = (person) => people.find((p) => p.id === person)?.name ?? person;
  const strangers = readOnly ? [] : chosen.filter((person) => !friends.some((f) => f.id === person));
  const add = (person) => { onAdd(person); setText(""); setActive(0); };
  const onKey = (e) => {
    if ((e.key === "Enter" || (e.key === "Tab" && query)) && shown) { e.preventDefault(); add(matches[Math.min(active, matches.length - 1)].id); }
    else if (e.key === "Enter") e.preventDefault();
    else if (e.key === "Backspace" && !text && chosen.length) onRemove(chosen[chosen.length - 1]);
    else if (e.key === "ArrowDown") { e.preventDefault(); setOpen(true); setActive((a) => Math.min(a + 1, matches.length - 1)); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setActive((a) => Math.max(a - 1, 0)); }
    else if (e.key === "Escape") setOpen(false);
  };
  return <div className={`to-line-wrap ${framed ? "framed" : ""}`}>
    <div className="to-line" role="group" aria-labelledby={`${id}-label`} onClick={() => input.current?.focus()}>
      <span className="to-line-label" id={`${id}-label`}>{label}:</span>
      {chosen.map((person) => <span key={person} className={`to-tag ${strangers.includes(person) ? "stranger" : ""} ${readOnly ? "read-only" : ""}`}
        title={strangers.includes(person) ? "Not your friend" : undefined}>
        <Avatar name={nameOf(person)} size="sm" />{nameOf(person)}
        {!readOnly && <button type="button" aria-label={`Remove ${nameOf(person)}`} onClick={(e) => { e.stopPropagation(); onRemove(person); }}><Icon name="x" /></button>}
      </span>)}
      {!readOnly && loaded && (friends.length
        ? <input ref={input} value={text} placeholder={chosen.length ? "" : "Add people"} aria-label={`${label}: add a friend`}
          role="combobox" aria-autocomplete="list" aria-expanded={shown} aria-controls={`${id}-list`}
          aria-activedescendant={shown ? `${id}-${matches[Math.min(active, matches.length - 1)].id}` : undefined}
          onChange={(e) => { setText(e.target.value); setActive(0); setOpen(true); }} onKeyDown={onKey}
          onFocus={() => setOpen(true)} onBlur={() => setOpen(false)} />
        : <Link className="text-accent" to="/friends">Add friends</Link>)}
    </div>
    {shown && <ul className="to-suggest" id={`${id}-list`} role="listbox" aria-label="Friends">
      {matches.map((f, i) => <li key={f.id} id={`${id}-${f.id}`} role="option" aria-selected={i === Math.min(active, matches.length - 1)}
        onMouseDown={(e) => e.preventDefault()} onClick={() => add(f.id)}>
        <Avatar name={f.name} size="sm" /><span className="grow">{f.name}</span><span className="to-suggest-id">{f.id}</span>
      </li>)}
    </ul>}
  </div>;
}

export function Status({ status }) {
  return <span className={`status ${status.tone}`}>{status.text}</span>;
}

const STALLED_MS = 20000;

// The current step while a request is in flight: `label` from the caller, or the step `poll` returns once a
// second. After 20 seconds on one step it says so.
export function WorkingIndicator({ label, poll }) {
  const started = useRef(Date.now());
  const [now, setNow] = useState(Date.now());
  const [polled, setPolled] = useState(null);
  useEffect(() => {
    let alive = true;
    const tick = () => {
      setNow(Date.now());
      if (poll) api(poll).then((step) => { if (alive) setPolled(step.label); }).catch(() => {});
    };
    tick();
    const timer = setInterval(tick, 1000);
    return () => { alive = false; clearInterval(timer); };
  }, [poll]);
  const current = label ?? polled ?? "Working";
  const changed = useRef({ label: current, at: Date.now() });
  if (changed.current.label !== current) changed.current = { label: current, at: Date.now() };
  const text = now - changed.current.at > STALLED_MS ? "Taking longer than usual" : current;
  return <div className="chat-working" role="status" aria-live="polite">
    <span className="chat-working-spinner" aria-hidden="true" /><span>{text}</span>
    <span className="chat-working-time" aria-hidden="true">{Math.max(0, Math.floor((now - started.current) / 1000))}s</span>
  </div>;
}

// The under-the-hood inspector's rows; shown only when the owner's service turns the inspector on.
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

// One chat or setup turn's steps, read when the fold opens.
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

// A group's color tile: the planned day when there is one, otherwise the title's first letter.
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

// The plan as an invite: the day large, then the time, then each other term.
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

export function domainOf(domains, id) {
  return domains?.find((d) => d.id === id);
}

// The exact must-have change waiting for owner confirmation.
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
    : item.before ? "Change must-have" : "Add must-have";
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

export function Menu({ items, label = "More", trigger = <Icon name="ellipsis" />, className = "btn ghost icon-only" }) {
  const [open, setOpen] = useState(false);
  const ref = useRef(null);
  useEffect(() => {
    const close = (e) => { if (!ref.current?.contains(e.target)) setOpen(false); };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, []);
  if (!items.length) return null;
  return (
    <div ref={ref} style={{ position: "relative" }}>
      <button className={className} aria-label={label} aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen(!open)}>
        {trigger}
      </button>
      {open && (
        <div className="menu" role="menu">
          {items.map((item) => (
            <button key={item.label} role="menuitem" className={item.danger ? "text-bad" : ""}
              onClick={() => { setOpen(false); item.onSelect(); }}>{item.label}</button>
          ))}
        </div>
      )}
    </div>
  );
}

export function Switch({ checked, onChange, label }) {
  return <button type="button" className="switch" role="switch" aria-checked={checked} aria-label={label}
    onClick={() => onChange(!checked)} />;
}
