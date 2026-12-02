import dayGridPlugin from "@fullcalendar/daygrid";
import interactionPlugin from "@fullcalendar/interaction";
import FullCalendar from "@fullcalendar/react";
import timeGridPlugin from "@fullcalendar/timegrid";
import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api.js";
import { groupCalendarEvents, groupTitle } from "../conversation.js";
import { Icon } from "../icons.jsx";
import { useApp } from "../context.js";
import { Switch } from "../components/controls.jsx";
import { navigate } from "../navigation.jsx";
import { toLocalInput, zonedIso } from "../zoned.js";

const newId = () => crypto.randomUUID().replace(/-/g, "").slice(0, 24);
const dayAfter = (day) => new Date(new Date(`${day}T12:00:00Z`).getTime() + 86400000).toISOString().slice(0, 10);
const dayLabel = (day, options = {}) => new Date(`${day}T12:00:00Z`).toLocaleDateString("en-US", {
  timeZone: "UTC", weekday: "long", month: "long", day: "numeric", ...options,
});

const WEEKDAYS = [["MO", "Mon"], ["TU", "Tue"], ["WE", "Wed"], ["TH", "Thu"], ["FR", "Fri"], ["SA", "Sat"], ["SU", "Sun"]];
const REPEATS = [["never", "Never"], ["daily", "Every day"], ["weekly", "Weekly"]];
const weekdayOf = (local) => WEEKDAYS[(new Date(`${local.slice(0, 10)}T12:00:00Z`).getUTCDay() + 6) % 7][0];
const locked = (event) => event.repeats && !event.repeat;

function EventEditor({ draft, timeZone, onClose, onSaved }) {
  const dialog = useRef(null);
  const [operationId] = useState(newId);
  const [summary, setSummary] = useState(draft.summary ?? "");
  const [start, setStart] = useState(toLocalInput(draft.start, timeZone));
  const [end, setEnd] = useState(toLocalInput(draft.end, timeZone));
  const [tentative, setTentative] = useState(Boolean(draft.tentative));
  const [repeat, setRepeat] = useState(!draft.repeat ? "never" : draft.repeat.days.length === 7 ? "daily" : "weekly");
  const [days, setDays] = useState(draft.repeat?.days ?? [weekdayOf(toLocalInput(draft.start, timeZone))]);
  const [until, setUntil] = useState(draft.repeat?.until ?? "");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [deleting, setDeleting] = useState(false);
  useEffect(() => { dialog.current?.showModal(); }, []);
  const run = async (request) => {
    setBusy(true);
    setError("");
    try {
      const result = await request();
      onSaved(result);
    } catch (e) {
      setError(e.status === 412 ? "Changed elsewhere" : e.body?.change?.error ?? e.message);
      setBusy(false);
    }
  };
  const save = (event) => {
    event.preventDefault();
    if (new Date(zonedIso(end, timeZone)) <= new Date(zonedIso(start, timeZone))) {
      setError("End must be after start");
      return;
    }
    if (repeat === "weekly" && !days.length) {
      setError("Choose at least one day");
      return;
    }
    const rule = repeat === "never" ? null : { days: repeat === "daily" ? WEEKDAYS.map(([day]) => day) : WEEKDAYS.map(([day]) => day).filter((day) => days.includes(day)), until: until || null };
    const body = { summary: summary.trim(), start: zonedIso(start, timeZone), end: zonedIso(end, timeZone), tentative };
    run(() => (draft.uid
      ? api(`/api/calendar/${encodeURIComponent(draft.uid)}`, { method: "PATCH", body: { ...body, etag: draft.etag, ...(JSON.stringify(rule) === JSON.stringify(draft.repeat ?? null) ? {} : { repeat: rule }) } })
      : api("/api/calendar", { method: "POST", body: { ...body, id: operationId, repeat: rule } })));
  };
  const toggleDay = (day) => setDays((chosen) => (chosen.includes(day) ? chosen.filter((d) => d !== day) : [...chosen, day]));
  const everyOccurrence = Boolean(draft.repeat) && repeat !== "never";
  const remove = () => run(() => api(`/api/calendar/${encodeURIComponent(draft.uid)}?etag=${encodeURIComponent(draft.etag)}`, { method: "DELETE" }));
  return (
    <dialog ref={dialog} className="calendar-editor" aria-label={draft.uid ? "Event details" : "New event"}
      onCancel={(e) => { e.preventDefault(); if (!busy) onClose(); }}>
      <div className="calendar-editor-head"><span className="calendar-editor-icon"><Icon name={locked(draft) ? "lock" : "calendar"} /></span>
        <h2 className="grow">{draft.uid ? "Event details" : "New event"}</h2>
        <button type="button" className="btn ghost icon-only" aria-label="Close event" disabled={busy} onClick={onClose}><Icon name="x" /></button>
      </div>
      {locked(draft) ? (
        <div className="calendar-editor-body stack">
          <h1>{summary}</h1>
          <div className="small muted">{dayLabel(start.slice(0, 10))}</div>
          <div>{new Date(draft.start).toLocaleTimeString("en-US", { timeZone, hour: "numeric", minute: "2-digit" })} – {new Date(draft.end).toLocaleTimeString("en-US", { timeZone, hour: "numeric", minute: "2-digit" })}</div>
          <div className="row small muted"><Icon name="lock" />Some repeats were edited, so this is read-only</div>
        </div>
      ) : (
        <form className="calendar-editor-body" onSubmit={save}>
          <label className="field"><span>Title</span><input className="input calendar-event-title" aria-label="Title" placeholder="Event name" value={summary} autoFocus required disabled={busy} onChange={(e) => setSummary(e.target.value)} /></label>
          {everyOccurrence ? <>
            <label className="field"><span>Starts at</span><input className="input" type="time" aria-label="Start time" value={start.slice(11, 16)} required disabled={busy} onChange={(e) => setStart(`${start.slice(0, 10)}T${e.target.value}`)} /></label>
            <label className="field"><span>Ends at</span><input className="input" type="time" aria-label="End time" value={end.slice(11, 16)} required disabled={busy} onChange={(e) => setEnd(`${end.slice(0, 10)}T${e.target.value}`)} /></label>
          </> : <>
            <label className="field"><span>Start</span><input className="input" type="datetime-local" aria-label="Start" value={start} required disabled={busy} onChange={(e) => setStart(e.target.value)} /></label>
            <label className="field"><span>End</span><input className="input" type="datetime-local" aria-label="End" value={end} required disabled={busy} onChange={(e) => setEnd(e.target.value)} /></label>
          </>}
          <div className="field"><span id="repeat-label">Repeats</span>
            <div className="segmented calendar-repeat" role="group" aria-labelledby="repeat-label">
              {REPEATS.map(([value, label]) => <button key={value} type="button" aria-pressed={repeat === value} disabled={busy} onClick={() => setRepeat(value)}>{label}</button>)}
            </div>
          </div>
          {repeat === "weekly" && <div className="calendar-repeat-days" role="group" aria-label="Days">
            {WEEKDAYS.map(([day, label]) => <button key={day} type="button" className="chip" aria-pressed={days.includes(day)} disabled={busy} onClick={() => toggleDay(day)}>{label}</button>)}
          </div>}
          {repeat !== "never" && <label className="field"><span>Last day <span className="field-optional">Optional</span></span>
            <input className="input" type="date" aria-label="Last day" value={until} disabled={busy} onChange={(e) => setUntil(e.target.value)} /></label>}
          {everyOccurrence && <div className="small muted">Changes apply to every occurrence.</div>}
          <div className="calendar-event-availability"><span>Tentative</span>
            <Switch label="Tentative" checked={tentative} onChange={(value) => !busy && setTentative(value)} /></div>
          {error && <div className="small text-bad" role="alert">{error}</div>}
          {deleting ? <div className="calendar-delete-confirm"><strong>{everyOccurrence ? "Delete this event and every repeat?" : "Delete this event?"}</strong><div className="row">
            <button type="button" className="btn" disabled={busy} onClick={() => setDeleting(false)}>Keep</button>
            <button type="button" className="btn danger" disabled={busy} onClick={remove}>Delete</button>
          </div></div> : <div className="calendar-editor-actions">
            {draft.uid && <button type="button" className="btn ghost danger" aria-label="Delete event" disabled={busy} onClick={() => setDeleting(true)}><Icon name="trash" />Delete</button>}
            <span className="grow" /><button type="button" className="btn" disabled={busy} onClick={onClose}>Cancel</button>
            <button className="btn primary" disabled={busy || !summary.trim() || !start || !end}>{busy ? "Saving" : "Save event"}</button>
          </div>
          }
        </form>
      )}
    </dialog>
  );
}

export function CalendarPage() {
  const { me, home, reloadHome } = useApp();
  const ref = useRef(null);
  const readVersion = useRef(0);
  const [range, setRange] = useState(null);
  const [events, setEvents] = useState([]);
  const [draft, setDraft] = useState(null);
  const [notice, setNotice] = useState("");
  const [unavailable, setUnavailable] = useState(false);
  const [initialDate] = useState(() => toLocalInput(new Date().toISOString(), me.timezone).slice(0, 10));
  const [selectedDay, setSelectedDay] = useState(initialDate);
  const [view, setView] = useState(window.innerWidth < 760 ? "timeGridDay" : "timeGridWeek");
  const tz = me.timezone;
  const query = new URLSearchParams(window.location.search);
  const focusedGroup = query.get("group");
  const focusedEvent = query.get("event");
  const dateQuery = query.get("date");
  const focusedDate = dateQuery && !Number.isNaN(new Date(dateQuery).getTime())
    ? /^\d{4}-\d{2}-\d{2}$/.test(dateQuery) ? zonedIso(`${dateQuery}T00:00`, tz) : dateQuery : null;
  const groupEvents = groupCalendarEvents(home?.groups ?? [], me.id, events);
  const focusedStart = groupEvents.find((g) => g.extendedProps.group === focusedGroup)?.start
    ?? events.find((event) => event.uid === focusedEvent)?.start ?? focusedDate;
  const eventTitle = (event) => {
    const group = event.linked_group && home?.groups.find((item) => item.id === event.group_id);
    return group ? groupTitle(group, me.id) : event.summary;
  };
  const zoneName = new Intl.DateTimeFormat("en-US", { timeZone: tz, timeZoneName: "short" }).formatToParts(new Date()).find((p) => p.type === "timeZoneName")?.value;
  // Named zones without a FullCalendar plugin use UTC dates as wall-clock values.
  const ownerDate = (date) => zonedIso(date.toISOString().slice(0, 16), tz);
  useEffect(() => {
    if (focusedStart) {
      const date = toLocalInput(focusedStart, tz);
      ref.current?.getApi().gotoDate(date);
      ref.current?.getApi().scrollToTime(`${date.slice(11, 16)}:00`);
      setSelectedDay(date.slice(0, 10));
    }
  }, [focusedStart, initialDate, tz]);

  const load = useCallback(async () => {
    if (!range) return;
    const version = ++readVersion.current;
    try {
      const data = await api(`/api/calendar?start=${encodeURIComponent(range.start)}&end=${encodeURIComponent(range.end)}`);
      if (version !== readVersion.current) return;
      setEvents(data.events);
      setUnavailable(false);
    } catch { if (version === readVersion.current) setUnavailable(true); }
  }, [range]);
  useEffect(() => { load(); const t = setInterval(load, 15000); return () => clearInterval(t); }, [load]);

  const changed = async (request) => {
    try {
      const result = await request();
      setNotice(result?.notices?.join(" ") ?? "");
      reloadHome();
      load();
      return true;
    } catch (e) {
      setNotice(e.status === 412 ? "Changed elsewhere" : e.body?.change?.error ?? e.message);
      return false;
    }
  };
  const move = async (info) => {
    const e = info.event;
    if (!e.extendedProps.uid || e.extendedProps.repeats || e.extendedProps.linked_group) { info.revert(); return; }
    const saved = await changed(() => api(`/api/calendar/${encodeURIComponent(e.extendedProps.uid)}`, {
      method: "PATCH", body: { start: ownerDate(e.start), end: ownerDate(e.end), etag: e.extendedProps.etag },
    }));
    if (!saved) info.revert();
    else chooseDay(e.start.toISOString().slice(0, 10));
  };
  const plans = groupEvents.map((g) => ({ ...g, start: toLocalInput(g.start, tz), end: toLocalInput(g.end, tz) }));
  const items = events.map((e) => ({
    id: `${e.uid}-${e.start}`, title: eventTitle(e), start: toLocalInput(e.start, tz), end: toLocalInput(e.end, tz), editable: !e.repeats && !e.linked_group,
    classNames: [e.linked_group ? "agreed-plan" : e.tentative ? "tentative" : "busy", locked(e) ? "locked" : ""],
    extendedProps: { ...e, ...(e.linked_group ? { group: e.group_id, state: "Agreed" } : {}) },
  }));
  const api_ = () => ref.current?.getApi();
  const chooseDay = (day) => { setSelectedDay(day); api_()?.gotoDate(day); };
  const dayStart = selectedDay && new Date(zonedIso(`${selectedDay}T00:00`, tz));
  const dayEnd = selectedDay && new Date(zonedIso(`${dayAfter(selectedDay)}T00:00`, tz));
  const agenda = [
    ...events.map((e) => ({ ...e, id: `${e.uid}-${e.start}`, title: eventTitle(e), state: e.linked_group ? "Agreed" : e.tentative ? "Tentative" : "Busy", ...(e.linked_group ? { group: e.group_id } : {}) })),
    ...groupEvents.map((g) => ({ id: g.id, title: g.title, start: g.start, end: g.end, group: g.extendedProps.group, state: g.extendedProps.state === "Agreed" ? "Agreed" : "Proposed" })),
  ].filter((e) => dayStart && new Date(e.start) < dayEnd && new Date(e.end) > dayStart)
    .sort((a, b) => new Date(a.start) - new Date(b.start) || a.title.localeCompare(b.title));
  const createEvent = () => {
    const now = new Date();
    const today = toLocalInput(now.toISOString(), tz).slice(0, 10);
    const day = selectedDay ?? today;
    const current = now.toISOString();
    now.setUTCMinutes(0, 0, 0); now.setUTCHours(now.getUTCHours() + 1);
    const nextHour = toLocalInput(now.toISOString(), tz);
    const start = day === today
      ? nextHour.slice(0, 10) === today ? now.toISOString() : zonedIso(toLocalInput(current, tz), tz)
      : zonedIso(`${day}T09:00`, tz);
    setDraft({ start, end: new Date(new Date(start).getTime() + 3600000).toISOString() });
  };
  const goToday = () => {
    const today = toLocalInput(new Date().toISOString(), tz);
    api_()?.gotoDate(today);
    setSelectedDay(today.slice(0, 10));
  };
  const eventTime = (e) => {
    const options = { timeZone: tz, hour: "numeric", minute: "2-digit" };
    const first = new Date(e.start), last = new Date(e.end);
    if (first <= dayStart && last >= dayEnd) return "All day";
    if (first < dayStart) return `Until ${last.toLocaleTimeString("en-US", options)}`;
    if (last > dayEnd) return `${first.toLocaleTimeString("en-US", options)} onward`;
    return `${first.toLocaleTimeString("en-US", options)} – ${last.toLocaleTimeString("en-US", options)}`;
  };
  return (
    <div className="calendar-page calendar-workspace">
      <header className="calendar-workspace-head"><div className="calendar-header-title"><h1>Calendar</h1><span className="muted" title={tz}>{zoneName}</span></div>
        <button className="btn primary" aria-label="New event" onClick={createEvent}><Icon name="plus" />New event</button>
      </header>
      <div className="calendar-toolbar">
        <div className="row calendar-navigation"><button className="btn" onClick={goToday}>Today</button>
          <button className="btn ghost icon-only" aria-label="Previous" onClick={() => api_()?.prev()}><Icon name="chevron-left" /></button>
          <button className="btn ghost icon-only" aria-label="Next" onClick={() => api_()?.next()}><Icon name="chevron-right" /></button>
          <h2>{range?.title ?? "Calendar"}</h2>
        </div>
        <div className="segmented" role="group" aria-label="View">
          {[["timeGridDay", "Day"], ["timeGridWeek", "Week"], ["dayGridMonth", "Month"]].map(([v, label]) => (
            <button key={v} aria-pressed={view === v} onClick={() => { setView(v); api_()?.changeView(v, selectedDay); }}>{label}</button>
          ))}
        </div>
      </div>
      {(notice || unavailable) && <div className={`calendar-notice ${unavailable ? "text-bad" : "muted"}`} role="status">
        <span>{unavailable ? "Calendar unavailable" : notice}</span>{unavailable && <button className="btn" onClick={load}>Retry</button>}
      </div>}
      <div className="calendar-workspace-body">
      <section className="calendar-grid-panel" aria-label="Calendar grid">
      {initialDate ? <FullCalendar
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
        slotMinTime="00:00:00"
        scrollTime="08:00:00"
        firstDay={1}
        dayMaxEvents={3}
        selectable
        selectMirror
        editable
        eventDurationEditable
        events={[...items, ...plans]}
        datesSet={(info) => {
          setRange({ start: ownerDate(info.start), end: ownerDate(info.end), title: info.view.title });
          const anchor = api_()?.getDate();
          if (anchor) setSelectedDay(anchor.toISOString().slice(0, 10));
        }}
        dayHeaderContent={(arg) => <button type="button" className="calendar-day-button" aria-pressed={selectedDay === arg.date.toISOString().slice(0, 10)}
          onClick={() => chooseDay(arg.date.toISOString().slice(0, 10))}>{arg.text}</button>}
        dayCellClassNames={(arg) => selectedDay === arg.date.toISOString().slice(0, 10) ? ["calendar-selected-day"] : []}
        dateClick={(info) => chooseDay(info.dateStr.slice(0, 10))}
        select={(info) => {
          chooseDay(info.startStr.slice(0, 10));
          if (!info.allDay) setDraft({ start: ownerDate(info.start), end: ownerDate(info.end) });
        }}
        eventClick={(info) => {
          if (info.event.extendedProps.group) {
            info.jsEvent.preventDefault();
            navigate(`/groups/${info.event.extendedProps.group}`);
            return;
          }
          setDraft(info.event.extendedProps);
        }}
        eventDrop={move}
        eventResize={move}
        eventClassNames={(info) => info.event.extendedProps.uid === focusedEvent ? ["calendar-focused-event"] : []}
        eventContent={(arg) => (
          <div className="fc-event-inner">
            {arg.event.extendedProps.group && <Icon name="message-square" />}
            {locked(arg.event.extendedProps) && <Icon name="lock" />}
            <span className="truncate">{arg.timeText && arg.view.type === "dayGridMonth" ? `${arg.timeText} ` : ""}{arg.event.title}</span>
          </div>
        )}
        eventDidMount={(info) => {
          if (info.event.extendedProps.group) {
            const open = () => navigate(`/groups/${info.event.extendedProps.group}`);
            info.el.tabIndex = 0;
            info.el.setAttribute("role", "link");
            info.el.setAttribute("aria-label", `${info.event.title}, ${info.event.extendedProps.state === "Agreed" ? "agreed" : "proposed"}. Open group conversation`);
            info.el.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); open(); } };
          }
        }}
      /> : <div className="calendar-loading" role="status">Loading calendar</div>}
      <div className="legend calendar-legend"><span><span className="swatch busy" />Busy</span><span><span className="swatch tentative" />Tentative</span>
        <span><span className="swatch proposed" />Proposed</span><span><span className="swatch agreed" />Agreed</span></div>
      </section>
      <aside className="calendar-agenda" aria-label="Selected day">
        <div className="calendar-agenda-head"><h2>{selectedDay ? dayLabel(selectedDay) : "Schedule"}</h2><span className="small muted">{agenda.length} {agenda.length === 1 ? "event" : "events"}</span></div>
        <div className="calendar-agenda-items">{agenda.length ? agenda.map((event) => {
          const body = <><div className="calendar-agenda-meta">
            <span>{event.state}</span>{locked(event) && <Icon name="lock" />}<span className="grow" />{event.group && <Icon name="chevron-right" />}</div>
            <strong>{event.title}</strong><span className="calendar-agenda-time">{eventTime(event)}</span></>;
          return event.group ? <a key={event.id} className={`calendar-agenda-item ${event.state.toLowerCase()}`} href={`/groups/${event.group}`}
            onClick={(e) => { if (!e.metaKey && !e.ctrlKey) { e.preventDefault(); navigate(`/groups/${event.group}`); } }}>{body}</a>
            : <button key={event.id} type="button" className={`calendar-agenda-item ${event.state.toLowerCase()} ${event.uid === focusedEvent ? "focused" : ""}`}
              onClick={() => setDraft(event)}>{body}</button>;
        }) : <div className="calendar-agenda-empty">Nothing on this day.</div>}</div>
      </aside>
      </div>
      {draft && <EventEditor draft={draft} timeZone={tz} onClose={() => { setDraft(null); api_()?.unselect(); }}
        onSaved={(result) => {
          setDraft(null);
          api_()?.unselect();
          const start = result?.change?.record?.start;
          if (start) { const date = toLocalInput(start, tz); api_()?.gotoDate(date); setSelectedDay(date.slice(0, 10)); }
          setNotice(result?.notices?.join(" ") || "Saved");
          load(); reloadHome();
        }} />}
    </div>
  );
}
