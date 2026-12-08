import { useEffect, useId, useRef, useState } from "react";
import { api } from "../api.js";
import { avatarHue } from "../format.js";
import { Icon } from "../icons.jsx";
import { Link } from "../navigation.jsx";

const STALLED_MS = 20000;

export function Wordmark() {
  return <>wingman<span>.ai</span></>;
}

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
