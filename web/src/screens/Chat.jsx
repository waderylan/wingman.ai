import { useEffect, useRef, useState } from "react";
import { api } from "../api.js";
import { Icon } from "../icons.jsx";
import { useApp } from "../main.jsx";
import { ConfirmCard, Link, usePoll } from "../ui.jsx";

const KIND = { event: ["calendar", "/calendar"], note: ["file-text", "/notes"], rule: ["list-checks", "/rules"] };
const VERB = { created: "Added", updated: "Updated", deleted: "Deleted", set: "Saved", removed: "Removed", cancelled: "Cancelled" };

function when(record, timeZone) {
  if (!record?.start) return "";
  const s = new Date(record.start), e = new Date(record.end);
  const day = s.toLocaleDateString("en-US", { timeZone, weekday: "short", month: "short", day: "numeric" });
  const time = (d) => d.toLocaleTimeString("en-US", { timeZone, hour: "numeric", minute: "2-digit" });
  return `${day}, ${time(s)} – ${time(e)}${record.tentative ? " · Tentative" : ""}`;
}

function Result({ change }) {
  const { me } = useApp();
  const [icon, to] = KIND[change.kind] ?? ["check", "/"];
  const to_ = change.kind === "note" && change.record?.id ? `/notes/${change.record.id}` : to;
  if (change.pending) return null;
  return (
    <Link to={to_} className={`result ${change.saved || change.action === "cancelled" ? "" : "failed"}`}>
      <Icon name={icon} />
      <span className="grow truncate">
        {change.saved || change.action === "cancelled" ? VERB[change.action] : "Not saved"} · {change.title || change.record?.summary || change.record?.title}
        {!change.saved && change.error && <span className="muted"> · {change.error}</span>}
      </span>
      <span className="when hide-sm">{when(change.record, me.timezone)}</span>
    </Link>
  );
}

export function ChatPage() {
  const { home, reloadHome, domains } = useApp();
  const { data, reload } = usePoll("/api/chat", 0);
  const [text, setText] = useState("");
  const [sending, setSending] = useState(null);
  const end = useRef(null);
  const entries = data?.entries ?? [];
  const pending = new Map((home?.confirmations ?? []).map((c) => [c.thread_id, c]));
  useEffect(() => { end.current?.scrollIntoView({ block: "end" }); }, [entries.length, sending]);
  const send = async () => {
    const message = text.trim();
    if (!message || sending) return;
    setText("");
    setSending(message);
    try {
      await api("/api/chat", { method: "POST", body: { message } });
    } finally {
      await reload();
      setSending(null);
      reloadHome();
    }
  };
  return (
    <div className="chat">
      <div className="thread">
        {entries.map((entry, i) => entry.role === "owner"
          ? <div key={i} className="msg-owner">{entry.text}</div>
          : (
            <div key={i} className="stack" style={{ gap: 6 }}>
              {entry.text && <div className="msg-reply">{entry.text}</div>}
              {entry.changes?.map((c, j) => <Result key={j} change={c} />)}
              {entry.changes?.filter((c) => c.pending && pending.has(c.thread_id)).map((c) => (
                <ConfirmCard key={c.thread_id} item={pending.get(c.thread_id)} domains={domains} onDone={() => { reload(); reloadHome(); }} />
              ))}
              {entry.notices?.map((n, j) => <div key={`n${j}`} className="small muted">{n}</div>)}
            </div>
          ))}
        {sending && <div className="msg-owner">{sending}</div>}
        {sending && <div className="working">Working…</div>}
        <div ref={end} />
      </div>
      <form className="composer" onSubmit={(e) => { e.preventDefault(); send(); }}>
        <textarea className="textarea" rows={1} placeholder="Message" aria-label="Message" value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } }} />
        <button className="btn primary icon-only lg" aria-label="Send" disabled={!text.trim() || Boolean(sending)}><Icon name="arrow-up" /></button>
      </form>
    </div>
  );
}
