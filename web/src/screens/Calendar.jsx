import dayGridPlugin from "@fullcalendar/daygrid";
import interactionPlugin from "@fullcalendar/interaction";
import FullCalendar from "@fullcalendar/react";
import timeGridPlugin from "@fullcalendar/timegrid";
import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api.js";
import { groupCalendarEvents } from "../conversation.js";
import { Icon } from "../icons.jsx";
import { useApp } from "../main.jsx";
import { Switch, navigate } from "../ui.jsx";
import { toLocalInput, zonedIso } from "../zoned.js";

const newId = () => crypto.randomUUID().replace(/-/g, "").slice(0, 24);

function EventPopover({ draft, timeZone, onClose, onSaved }) {
  const [summary, setSummary] = useState(draft.summary ?? "");
  const [start, setStart] = useState(toLocalInput(draft.start, timeZone));
  const [end, setEnd] = useState(toLocalInput(draft.end, timeZone));
  const [tentative, setTentative] = useState(Boolean(draft.tentative));
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const run = async (request) => {
    setBusy(true);
    try {
      await request();
      onSaved();
    } catch (e) {
      setError(e.status === 412 ? "Changed elsewhere" : e.body?.change?.error ?? e.message);
      setBusy(false);
    }
  };
  const save = () => run(() => (draft.uid
    ? api(`/api/calendar/${encodeURIComponent(draft.uid)}`, { method: "PATCH", body: { summary, start: zonedIso(start, timeZone), end: zonedIso(end, timeZone), tentative, etag: draft.etag } })
    : api("/api/calendar", { method: "POST", body: { id: newId(), summary, start: zonedIso(start, timeZone), end: zonedIso(end, timeZone), tentative } })));
  const remove = () => run(() => api(`/api/calendar/${encodeURIComponent(draft.uid)}?etag=${encodeURIComponent(draft.etag)}`, { method: "DELETE" }));
  const style = { top: Math.min(draft.y, window.innerHeight - 330), left: Math.max(16, Math.min(draft.x, window.innerWidth - 316)) };
  return (
    <div className="popover" style={style} role="dialog" aria-label={draft.uid ? "Edit event" : "New event"}
      onKeyDown={(e) => e.key === "Escape" && onClose()}>
      {draft.repeats ? (
        <>
          <div className="row"><Icon name="lock" /><span className="grow" style={{ fontWeight: 600 }}>{summary}</span></div>
          <div className="small muted">Repeats · read-only</div>
          <div className="row" style={{ justifyContent: "flex-end" }}><button className="btn" onClick={onClose}>Close</button></div>
        </>
      ) : (
        <>
          <input className="input" aria-label="Title" placeholder="Title" value={summary} autoFocus onChange={(e) => setSummary(e.target.value)} />
          <input className="input" type="datetime-local" aria-label="Start" value={start} onChange={(e) => setStart(e.target.value)} />
          <input className="input" type="datetime-local" aria-label="End" value={end} onChange={(e) => setEnd(e.target.value)} />
          <div className="toggle-row"><span className="grow">Tentative</span><Switch label="Tentative" checked={tentative} onChange={setTentative} /></div>
          {error && <div className="small text-bad">{error}</div>}
          <div className="row">
            {draft.uid && <button className="btn ghost danger icon-only" aria-label="Delete" disabled={busy} onClick={remove}><Icon name="trash" /></button>}
            <span className="grow" />
            <button className="btn" onClick={onClose}>Cancel</button>
            <button className="btn primary" disabled={busy || !summary.trim() || !start || !end} onClick={save}>Save</button>
          </div>
        </>
      )}
    </div>
  );
}

export function CalendarPage() {
  const { me, home, reloadHome } = useApp();
  const ref = useRef(null);
  const [range, setRange] = useState(null);
  const [events, setEvents] = useState([]);
  const [draft, setDraft] = useState(null);
  const [notice, setNotice] = useState("");
  const [initialDate, setInitialDate] = useState(null);
  const [view, setView] = useState(window.innerWidth < 760 ? "timeGridDay" : "timeGridWeek");
  const tz = me.timezone;
  const focusedGroup = new URLSearchParams(window.location.search).get("group");
  const groupEvents = groupCalendarEvents(home?.groups ?? [], me.id);
  const focusedStart = groupEvents.find((g) => g.extendedProps.group === focusedGroup)?.start;
  // Named zones without a FullCalendar plugin use UTC dates as wall-clock values.
  const ownerDate = (date) => zonedIso(date.toISOString().slice(0, 16), tz);
  useEffect(() => {
    let alive = true;
    const start = new Date(), end = new Date(start.getTime() + 31 * 86400000);
    api(`/api/calendar?start=${encodeURIComponent(start.toISOString())}&end=${encodeURIComponent(end.toISOString())}`)
      .then((data) => {
        if (alive) {
          const next = [...data.events, ...groupEvents].filter((e) => new Date(e.start) >= start)
            .sort((a, b) => new Date(a.start) - new Date(b.start))[0];
          setInitialDate(toLocalInput(focusedStart ?? next?.start ?? start.toISOString(), tz));
        }
      })
      .catch(() => { if (alive) { setInitialDate(toLocalInput(start.toISOString(), tz)); setNotice("Calendar unavailable"); } });
    return () => { alive = false; };
  }, [tz, focusedStart]);
  useEffect(() => {
    if (focusedStart) ref.current?.getApi().gotoDate(toLocalInput(focusedStart, tz));
  }, [focusedStart, tz]);

  const load = useCallback(async () => {
    if (!range) return;
    try {
      const data = await api(`/api/calendar?start=${encodeURIComponent(range.start)}&end=${encodeURIComponent(range.end)}`);
      setEvents(data.events);
    } catch { setNotice("Calendar unavailable"); }
  }, [range]);
  useEffect(() => { load(); const t = setInterval(load, 15000); return () => clearInterval(t); }, [load]);

  const changed = async (request) => {
    try {
      const result = await request();
      setNotice(result?.notices?.join(" · ") ?? "");
      reloadHome();
    } catch (e) {
      setNotice(e.status === 412 ? "Changed elsewhere" : e.body?.change?.error ?? e.message);
    }
    load();
  };
  const move = (info) => {
    const e = info.event;
    changed(() => api(`/api/calendar/${encodeURIComponent(e.extendedProps.uid)}`, {
      method: "PATCH", body: { start: ownerDate(e.start), end: ownerDate(e.end), etag: e.extendedProps.etag },
    }));
  };
  const plans = groupEvents.map((g) => ({ ...g, start: toLocalInput(g.start, tz), end: toLocalInput(g.end, tz) }));
  const items = events.map((e) => ({
    id: `${e.uid}-${e.start}`, title: e.summary, start: toLocalInput(e.start, tz), end: toLocalInput(e.end, tz), editable: !e.repeats,
    classNames: [e.tentative ? "tentative" : "busy", e.repeats ? "locked" : ""],
    extendedProps: e,
  }));
  const api_ = () => ref.current?.getApi();
  return (
    <div className="calendar-page">
      <div className="row" style={{ flexWrap: "wrap", gap: 8 }}>
        <button className="btn" onClick={() => api_()?.today()}>Today</button>
        <button className="btn ghost icon-only" aria-label="Previous" onClick={() => api_()?.prev()}><Icon name="chevron-left" /></button>
        <button className="btn ghost icon-only" aria-label="Next" onClick={() => api_()?.next()}><Icon name="chevron-right" /></button>
        <h1 className="grow cal-title" style={{ fontSize: 17 }}>{range?.title}</h1>
        {notice && <span className="small muted hide-sm">{notice}</span>}
        <div className="segmented" role="group" aria-label="View">
          {[["timeGridDay", "Day"], ["timeGridWeek", "Week"], ["dayGridMonth", "Month"]].map(([v, label]) => (
            <button key={v} aria-pressed={view === v} onClick={() => { setView(v); api_()?.changeView(v); }}>{label}</button>
          ))}
        </div>
        <button className="btn primary icon-only" aria-label="New event" onClick={(e) => {
          const start = new Date(); start.setMinutes(0, 0, 0); start.setHours(start.getHours() + 1);
          setDraft({ start: start.toISOString(), end: new Date(start.getTime() + 3600000).toISOString(), x: e.clientX - 300, y: e.clientY + 12 });
        }}><Icon name="plus" /></button>
      </div>
      {notice && <span className="small muted" style={{ display: window.innerWidth < 760 ? "block" : "none" }}>{notice}</span>}
      {initialDate && <FullCalendar
        ref={ref}
        plugins={[timeGridPlugin, dayGridPlugin, interactionPlugin]}
        initialView={view}
        initialDate={initialDate}
        timeZone={tz}
        now={() => toLocalInput(new Date().toISOString(), tz)}
        headerToolbar={false}
        height="100%"
        nowIndicator
        allDaySlot={false}
        slotMinTime="06:00:00"
        scrollTime="08:00:00"
        firstDay={1}
        dayMaxEvents={3}
        selectable
        selectMirror
        editable
        eventDurationEditable
        events={[...items, ...plans]}
        datesSet={(info) => setRange({ start: ownerDate(info.start), end: ownerDate(info.end), title: info.view.title })}
        select={(info) => setDraft({ start: ownerDate(info.start), end: ownerDate(info.end), x: info.jsEvent?.clientX ?? 200, y: info.jsEvent?.clientY ?? 200 })}
        eventClick={(info) => {
          if (info.event.extendedProps.group) {
            info.jsEvent.preventDefault();
            navigate(`/groups/${info.event.extendedProps.group}`);
            return;
          }
          setDraft({ ...info.event.extendedProps, x: info.jsEvent.clientX, y: info.jsEvent.clientY });
        }}
        eventDrop={move}
        eventResize={move}
        eventContent={(arg) => (
          <div className="fc-event-inner">
            {arg.event.extendedProps.group && <Icon name="message-square" />}
            {arg.event.extendedProps.repeats && <Icon name="lock" />}
            <span className="truncate">{arg.timeText && arg.view.type === "dayGridMonth" ? `${arg.timeText} ` : ""}{arg.event.title}</span>
          </div>
        )}
        eventDidMount={(info) => {
          if (info.event.extendedProps.group) {
            const open = () => navigate(`/groups/${info.event.extendedProps.group}`);
            info.el.tabIndex = 0;
            info.el.setAttribute("role", "link");
            info.el.setAttribute("aria-label", `${info.event.title} · ${info.event.extendedProps.state === "Agreed" ? "Agreed" : "Proposed"} · Open group conversation`);
            info.el.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); open(); } };
          }
        }}
      />}
      <div className="legend small muted"><span><span className="dot calendar-busy" />Busy</span>
        <span><span className="dot accent" />Proposed</span><span><span className="dot ok" />Agreed</span></div>
      {draft && <EventPopover draft={draft} timeZone={tz} onClose={() => setDraft(null)}
        onSaved={() => { setDraft(null); load(); reloadHome(); }} />}
    </div>
  );
}
