import { useEffect, useRef, useState } from "react";
import { api } from "../api.js";
import { relativeTime } from "../format.js";
import { Icon } from "../icons.jsx";
import { Link, navigate, usePoll } from "../ui.jsx";

function Editor({ noteId, onSaved }) {
  const [note, setNote] = useState(null);
  const [content, setContent] = useState("");
  const [state, setState] = useState("");
  const timer = useRef(null);
  const etag = useRef(null);
  const pending = useRef(null);
  const saving = useRef(Promise.resolve());
  const blocked = useRef(false);
  const load = async () => {
    const value = await api(`/api/notes/${noteId}`);
    etag.current = value.etag;
    setNote(value);
    setContent(value.content);
    setState("");
    blocked.current = false;
  };
  useEffect(() => { load(); return () => { flush(); }; }, [noteId]);
  const save = async (text) => {
    if (blocked.current) return;
    setState("Saving");
    try {
      const result = await api(`/api/notes/${noteId}`, { method: "PUT", body: { content: text, etag: etag.current } });
      etag.current = result.change.record.etag;
      if (pending.current === null) setState("Saved");
      onSaved();
    } catch (e) {
      blocked.current = true;
      setState(e.status === 412 ? "stale" : "Not saved");
    }
  };
  const flush = () => {
    clearTimeout(timer.current);
    if (pending.current !== null) {
      const text = pending.current;
      pending.current = null;
      saving.current = saving.current.then(() => save(text));
    }
    return saving.current;
  };
  const edit = (text) => {
    setContent(text);
    setState("");
    pending.current = text;
    clearTimeout(timer.current);
    timer.current = setTimeout(flush, 800);
  };
  const remove = async () => {
    clearTimeout(timer.current);
    pending.current = null;
    await saving.current;
    await api(`/api/notes/${noteId}?etag=${encodeURIComponent(etag.current)}`, { method: "DELETE" });
    onSaved();
    navigate("/notes");
  };
  if (!note) return <div className="editor" />;
  return (
    <div className="editor">
      <div className="row">
        <Link to="/notes" className="btn ghost icon-only notes-back" aria-label="Notes"><Icon name="chevron-left" /></Link>
        <h1 className="grow truncate">{note.title}</h1>
        {state === "stale"
          ? <span className="row small text-bad">Changed elsewhere<button className="btn" onClick={load}>Reload</button></span>
          : <span className="small faint">{state}</span>}
        <button className="btn ghost icon-only" aria-label="Delete note" onClick={remove}><Icon name="trash" /></button>
      </div>
      <textarea aria-label="Note" value={content} onChange={(e) => edit(e.target.value)} />
    </div>
  );
}

export function NotesPage({ noteId }) {
  const { data, reload } = usePoll("/api/notes", 20);
  const [creating, setCreating] = useState(false);
  const [title, setTitle] = useState("");
  const create = async (e) => {
    e.preventDefault();
    const result = await api("/api/notes", { method: "POST", body: { title: title.trim(), content: "" } });
    setCreating(false);
    setTitle("");
    await reload();
    navigate(`/notes/${result.change.record.id}`);
  };
  return (
    <div className={`notes ${noteId ? "editing" : ""}`}>
      <div className="notes-list">
        <div className="row" style={{ padding: "0 4px 10px 10px" }}>
          <h2 className="grow hide-sm">Notes</h2><span className="grow" />
          <button className="btn ghost icon-only" aria-label="New note" onClick={() => setCreating(true)}><Icon name="plus" /></button>
        </div>
        {creating && (
          <form onSubmit={create} style={{ padding: "0 4px 8px" }}>
            <input className="input" aria-label="Title" placeholder="Title" autoFocus value={title}
              onChange={(e) => setTitle(e.target.value)} onBlur={() => !title && setCreating(false)} />
          </form>
        )}
        {data?.notes.length === 0 && <div className="empty" style={{ padding: "8px 10px" }}>No notes</div>}
        {data?.notes.map((n) => (
          <Link key={n.id} to={`/notes/${n.id}`} className="note-link" aria-current={String(n.id) === noteId ? "page" : undefined}>
            <span className="truncate" style={{ fontWeight: 500 }}>{n.title}</span>
            <span className="small faint">{relativeTime(n.modified * 1000)}</span>
          </Link>
        ))}
      </div>
      {noteId ? <Editor key={noteId} noteId={noteId} onSaved={reload} /> : <div className="editor" />}
    </div>
  );
}
