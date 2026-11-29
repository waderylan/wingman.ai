import { useEffect, useRef, useState } from "react";
import { api } from "../api.js";
import { relativeTime } from "../format.js";
import { Icon } from "../icons.jsx";
import { useApp } from "../main.jsx";
import { Link, navigate, usePoll } from "../ui.jsx";

const draftKey = (id) => `note-draft:${id}`;
const DRAFT_CHANGED = "notes-draft-changed";
const noteSaves = new Map();
const noteCreates = new Map();
function readDraft(id) {
  try { return JSON.parse(sessionStorage.getItem(draftKey(id))); }
  catch { return null; }
}
function keepDraft(id, content, etag, status = "Draft", error = "") {
  try {
    sessionStorage.setItem(draftKey(id), JSON.stringify({ content, etag, status, error }));
    window.dispatchEvent(new CustomEvent(DRAFT_CHANGED, { detail: { id: String(id), status } }));
  }
  catch { /* Pending editor text remains available when browser storage is unavailable. */ }
}
function clearDraft(id, content) {
  try {
    const draft = readDraft(id);
    if (draft && (content === undefined || draft.content === content)) {
      sessionStorage.removeItem(draftKey(id));
      window.dispatchEvent(new CustomEvent(DRAFT_CHANGED, { detail: { id: String(id), status: "Saved" } }));
    }
  } catch { /* The saved note remains authoritative. */ }
}
const noteDate = (stamp, timeZone) => stamp ? new Date(stamp).toLocaleString("en-US", {
  timeZone, month: "short", day: "numeric", year: "numeric", hour: "numeric", minute: "2-digit",
}) : "";

function Editor({ noteId, metadata, timeZone, onSaved, onNew }) {
  const [note, setNote] = useState(null);
  const [content, setContent] = useState("");
  const [status, setStatus] = useState("Loading");
  const [error, setError] = useState("");
  const [deleting, setDeleting] = useState(false);
  const [loading, setLoading] = useState(true);
  const [savedAt, setSavedAt] = useState(null);
  const timer = useRef(null);
  const etag = useRef(null);
  const pending = useRef(null);
  const text = useRef("");
  const savedText = useRef("");
  const saving = useRef(Promise.resolve());
  const blocked = useRef("");
  const mounted = useRef(true);
  const deleted = useRef(false);
  const show = (value, reason = "") => {
    if (mounted.current) { setStatus(value); setError(reason); }
  };
  const saved = (value, savedContent) => {
    etag.current = value.etag;
    savedText.current = savedContent;
    clearDraft(noteId, savedContent);
    if (text.current !== savedContent && readDraft(noteId)?.content === text.current) keepDraft(noteId, text.current, value.etag);
    if (mounted.current) setSavedAt(Date.now());
    show(text.current === savedContent ? "Saved" : "Unsaved");
  };
  const load = async (discard = false) => {
    setLoading(true);
    try {
      await noteSaves.get(String(noteId));
      const value = await api(`/api/notes/${noteId}`);
      if (!mounted.current) return;
      const draft = discard ? null : readDraft(noteId);
      etag.current = value.etag;
      savedText.current = value.content;
      text.current = draft?.content ?? value.content;
      pending.current = text.current === value.content ? null : text.current;
      blocked.current = draft && pending.current !== null ? draft.etag !== value.etag ? "Changed elsewhere"
        : ["Not saved", "Changed elsewhere"].includes(draft.status) ? draft.status : "" : "";
      if (blocked.current) keepDraft(noteId, text.current, draft.etag, blocked.current, draft.error);
      if (discard || pending.current === null) clearDraft(noteId);
      setNote(value);
      setContent(text.current);
      setSavedAt(null);
      show(blocked.current || (pending.current !== null ? "Unsaved" : "Saved"), blocked.current === "Not saved" ? draft.error : "");
    } catch (e) { show("Unavailable", e.message); }
    finally { if (mounted.current) setLoading(false); }
  };
  const save = async (value) => {
    if (blocked.current || deleted.current) {
      if (pending.current === null && !deleted.current) pending.current = text.current;
      return;
    }
    if (value === savedText.current) {
      clearDraft(noteId, value);
      show(text.current === value ? "Saved" : "Unsaved");
      return;
    }
    show("Saving");
    try {
      const result = await api(`/api/notes/${noteId}`, { method: "PUT", body: { content: value, etag: etag.current } });
      saved(result.change.record, value);
      onSaved();
    } catch (e) {
      blocked.current = e.status === 412 ? "Changed elsewhere" : "Not saved";
      pending.current = text.current;
      const reason = e.status === 412 ? "" : e.body?.change?.error ?? e.message;
      keepDraft(noteId, text.current, etag.current, blocked.current, reason);
      show(blocked.current, reason);
    }
  };
  const flush = () => {
    clearTimeout(timer.current);
    if (pending.current !== null && !deleted.current) {
      const value = pending.current;
      pending.current = null;
      saving.current = (noteSaves.get(String(noteId)) ?? saving.current).then(() => save(value));
      const job = saving.current;
      noteSaves.set(String(noteId), job);
      const finished = () => { if (noteSaves.get(String(noteId)) === job) noteSaves.delete(String(noteId)); };
      job.then(finished, finished);
    }
    return saving.current;
  };
  useEffect(() => {
    mounted.current = true;
    load();
    return () => { mounted.current = false; flush(); };
  }, [noteId]);
  const edit = (value) => {
    text.current = value;
    setContent(value);
    keepDraft(noteId, value, etag.current, blocked.current || "Draft", error);
    pending.current = value;
    show(blocked.current || "Unsaved");
    clearTimeout(timer.current);
    if (!blocked.current) timer.current = setTimeout(flush, 800);
  };
  const retry = async () => {
    clearTimeout(timer.current);
    await saving.current;
    setLoading(true);
    try {
      const value = await api(`/api/notes/${noteId}`);
      if (value.content === text.current) {
        pending.current = null;
        blocked.current = "";
        saved(value, text.current);
        onSaved();
      } else if (value.etag !== etag.current) {
        blocked.current = "Changed elsewhere";
        keepDraft(noteId, text.current, etag.current, blocked.current);
        show(blocked.current);
      } else {
        blocked.current = "";
        pending.current = text.current;
        await flush();
      }
    } catch (e) {
      blocked.current = "Not saved";
      keepDraft(noteId, text.current, etag.current, blocked.current, e.message);
      show(blocked.current, e.message);
    }
    finally { if (mounted.current) setLoading(false); }
  };
  const reloadSaved = async () => {
    if (text.current !== savedText.current && !window.confirm("Discard unsaved edits and reload the saved note?")) return;
    clearTimeout(timer.current);
    pending.current = null;
    await saving.current;
    await load(true);
  };
  const remove = async () => {
    if (!window.confirm(`Delete "${note.title}"?`)) return;
    setDeleting(true);
    clearTimeout(timer.current);
    pending.current = null;
    await saving.current;
    try {
      await api(`/api/notes/${noteId}?etag=${encodeURIComponent(etag.current)}`, { method: "DELETE" });
      deleted.current = true;
      clearDraft(noteId);
      onSaved();
      navigate("/notes");
    } catch (e) {
      blocked.current = e.status === 412 ? "Changed elsewhere" : "Not saved";
      show(blocked.current, e.body?.change?.error ?? e.message);
      setDeleting(false);
    }
  };
  const tone = status === "Saved" ? "ok" : ["Not saved", "Changed elsewhere", "Unavailable"].includes(status) ? "bad" : status === "Saving" ? "accent" : "warn";
  const changed = content !== savedText.current;
  const stamp = savedAt ?? (metadata?.modified ? metadata.modified * 1000 : null);
  return <section className="note-editor-pane" aria-label="Note editor">
    <div className="note-editor-toolbar">
      <Link to="/notes" className="btn ghost icon-only note-back" aria-label="Back to notes"><Icon name="chevron-left" /></Link>
      <span className="note-private"><Icon name="lock" />Private</span>
      <span className={`note-save-state ${tone}`} role="status"><span className={`dot ${tone}`} />{status}</span>
      <button className="btn ghost icon-only note-new-mobile" aria-label="New note" onClick={onNew}><Icon name="plus" /></button>
      {note && <button className="btn ghost icon-only" aria-label="Delete note" disabled={loading || deleting || status === "Saving"} onClick={remove}><Icon name="trash" /></button>}
    </div>
    {note ? <>
      <div className="note-document-head">
        <h1>{note.title}</h1>
        <div className="note-document-meta">{note.category && <span>{note.category}</span>}{stamp && <time dateTime={new Date(stamp).toISOString()}>{noteDate(stamp, timeZone)}</time>}</div>
      </div>
      {(error || blocked.current) && <div className="note-error" role="alert">
        <span className="grow">{error || status}</span>
        {status === "Changed elsewhere" ? <button className="btn" onClick={reloadSaved} disabled={loading}>Reload saved</button>
          : <button className="btn" onClick={retry} disabled={loading}>Retry</button>}
      </div>}
      <textarea className="note-content" aria-label="Note" placeholder="Write a note" value={content} disabled={loading || deleting} onChange={(e) => edit(e.target.value)} />
      <div className="note-editor-footer"><span>{content.trim() ? content.trim().split(/\s+/).length : 0} words</span>
        {changed && !blocked.current && <button className="btn" onClick={flush} disabled={loading || deleting || status === "Saving"}>Save</button>}
      </div>
    </> : <div className="note-editor-empty">{loading ? <span className="small muted">Loading note</span> : <>
      <Icon name="file-text" /><h2>Note unavailable</h2><button className="btn" onClick={() => load()}>Retry</button>
    </>}</div>}
  </section>;
}

export function NotesPage({ noteId }) {
  const { me } = useApp();
  const { data, error, reload } = usePoll("/api/notes", 20);
  const titleKey = `new-note-title:${me.id}`;
  const [query, setQuery] = useState("");
  const [creating, setCreating] = useState(() => Boolean(sessionStorage.getItem(titleKey)) && !noteId);
  const [title, setTitle] = useState(() => sessionStorage.getItem(titleKey) ?? "");
  const [createError, setCreateError] = useState("");
  const [busy, setBusy] = useState(() => noteCreates.has(me.id));
  const [lastSelected, setLastSelected] = useState("");
  const [, refreshDrafts] = useState(0);
  const mounted = useRef(false);
  const createIntent = useRef(null);
  useEffect(() => {
    mounted.current = true;
    const moved = () => { createIntent.current = null; setCreating(false); };
    window.addEventListener("popstate", moved);
    const pendingCreate = noteCreates.get(me.id);
    if (pendingCreate) pendingCreate.then(() => {
      if (mounted.current) { setTitle(""); setCreating(false); reload(); }
    }, (err) => {
      if (mounted.current) setCreateError(err.body?.change?.error ?? err.message);
    }).finally(() => { if (mounted.current) setBusy(false); });
    return () => { mounted.current = false; createIntent.current = null; window.removeEventListener("popstate", moved); };
  }, [me.id]);
  const changeTitle = (value) => {
    setTitle(value);
    sessionStorage.setItem(titleKey, value);
  };
  useEffect(() => {
    const changed = () => refreshDrafts((value) => value + 1);
    window.addEventListener(DRAFT_CHANGED, changed);
    return () => window.removeEventListener(DRAFT_CHANGED, changed);
  }, []);
  const notes = data?.notes ?? [];
  const term = query.trim().toLocaleLowerCase();
  const visible = notes.filter((n) => `${n.title} ${n.category ?? ""}`.toLocaleLowerCase().includes(term));
  const selectedId = String(noteId ?? (visible.some((n) => String(n.id) === lastSelected) ? lastSelected : visible[0]?.id) ?? "");
  useEffect(() => { if (selectedId && !query) setLastSelected(selectedId); }, [selectedId, query]);
  const metadata = notes.find((n) => String(n.id) === String(selectedId));
  const beginCreate = () => {
    if (noteId) navigate("/notes");
    setCreating(true);
    setCreateError("");
  };
  const create = async (e) => {
    e.preventDefault();
    if (!title.trim() || busy) return;
    setBusy(true);
    setCreateError("");
    const intent = {};
    createIntent.current = intent;
    const operationKey = `note-create-operation:${me.id}`;
    let operation;
    try { operation = JSON.parse(sessionStorage.getItem(operationKey)); } catch { operation = null; }
    if (!operation || operation.title !== title.trim()) operation = { title: title.trim(), content: "", operation_id: crypto.randomUUID() };
    sessionStorage.setItem(operationKey, JSON.stringify(operation));
    const request = api("/api/notes", { method: "POST", body: operation });
    noteCreates.set(me.id, request);
    try {
      const result = await request;
      sessionStorage.removeItem(operationKey);
      sessionStorage.removeItem(titleKey);
      if (mounted.current) setTitle("");
      if (!mounted.current || createIntent.current !== intent) return;
      setCreating(false);
      setQuery("");
      await reload();
      if (mounted.current && createIntent.current === intent) navigate(`/notes/${result.change.record.id}`);
    } catch (e) { if (mounted.current) setCreateError(e.body?.change?.error ?? e.message); }
    finally {
      if (noteCreates.get(me.id) === request) noteCreates.delete(me.id);
      if (mounted.current) { setBusy(false); reload(); }
    }
  };
  return <div className={`notes-workspace ${noteId ? "note-open" : ""}`}>
    <aside className="note-index" aria-label="Notes list">
      <div className="note-index-head"><h1>Notes <span>{notes.length}</span></h1>
        <button className="btn primary" aria-label="New note" disabled={busy} onClick={beginCreate}><Icon name="plus" /><span>New note</span></button>
      </div>
      <div className="note-search"><input className="input" type="search" aria-label="Search titles or categories" placeholder="Search titles or categories" value={query} onChange={(e) => setQuery(e.target.value)} /></div>
      {creating && <form className="note-create" onSubmit={create}>
        <input className="input" aria-label="Title" placeholder="Note title" maxLength={200} autoFocus value={title} disabled={busy} onChange={(e) => changeTitle(e.target.value)} onKeyDown={(e) => { if (e.key === "Escape" && !busy) setCreating(false); }} />
        {createError && <span className="small text-bad" role="alert">{createError}</span>}
        <div className="row"><button type="button" className="btn" disabled={busy} onClick={() => { setCreating(false); changeTitle(""); }}>Cancel</button>
          <button className="btn primary" disabled={busy || !title.trim()}>{busy ? "Creating" : "Create note"}</button></div>
      </form>}
      {error && <div className="note-list-error" role="alert"><span>Notes unavailable</span><button className="btn" onClick={reload}>Retry</button></div>}
      <div className="note-results">
        {visible.map((n) => {
          const draft = readDraft(n.id);
          const draftStatus = draft ? draft.status || "Draft" : "";
          const draftTone = ["Not saved", "Changed elsewhere"].includes(draftStatus) ? "bad" : "warn";
          return <Link key={n.id} to={`/notes/${n.id}`} className="note-result" aria-current={String(n.id) === String(selectedId) ? "page" : undefined}>
          <span className="note-result-icon"><Icon name="file-text" /></span>
          <span className="note-result-body"><strong>{n.title}</strong><span className="note-result-subline">
            <span>{n.category || new Date(n.modified * 1000).toLocaleDateString("en-US", { timeZone: me.timezone, month: "short", day: "numeric", year: "numeric" })}</span>
            {draftStatus && <span className={`note-draft-state ${draftTone}`}><span className={`dot ${draftTone}`} />{draftStatus}</span>}
          </span></span>
          {!draftStatus && <time dateTime={new Date(n.modified * 1000).toISOString()}>{relativeTime(n.modified * 1000)}</time>}
        </Link>})}
        {data && !visible.length && <div className="note-list-empty"><Icon name="file-text" /><span>{query ? "No matching notes" : "No notes"}</span>
          {query ? <button className="btn" onClick={() => setQuery("")}>Clear search</button> : <button className="btn" onClick={beginCreate}>New note</button>}
        </div>}
        {!data && !error && <div className="note-list-empty small muted">Loading notes</div>}
      </div>
    </aside>
    {creating ? <section className="note-editor-pane note-create-preview" aria-label="New note">
      <div className="note-editor-toolbar"><span className="note-save-state" role="status"><span className="dot" />{busy ? "Creating" : "Draft"}</span></div>
      <div className="note-document-head"><h1>{title || "New note"}</h1></div>
    </section> : selectedId ? <Editor key={selectedId} noteId={selectedId} metadata={metadata} timeZone={me.timezone} onSaved={reload} onNew={beginCreate} />
      : <section className="note-editor-pane note-editor-empty"><Icon name="file-text" /><h2>{query ? "No matching notes" : "Notes"}</h2>
        {data && !notes.length && <button className="btn primary" onClick={beginCreate}><Icon name="plus" />New note</button>}
      </section>}
  </div>;
}
