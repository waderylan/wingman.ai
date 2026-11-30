import { useState } from "react";
import { api } from "../api.js";
import { groupStatus, relativeTime } from "../format.js";
import { Icon } from "../icons.jsx";
import { useApp } from "../main.jsx";
import { groupSummary, groupTitle } from "../conversation.js";
import { Avatars, ConfirmCard, Link, Status, TypeIcon } from "../ui.jsx";

function Row({ title, asks, children }) {
  return (
    <div className="item">
      <div className="grow">
        <div className="truncate" style={{ fontWeight: 500 }}>{title}</div>
        <div className="small muted">{asks}</div>
      </div>
      <div className="row">{children}</div>
    </div>
  );
}

export function Home() {
  const { home, reloadHome, domains, me } = useApp();
  const titleFor = (id, fallback) => {
    const group = home?.groups.find((g) => g.id === id);
    return group ? groupTitle(group, me.id) : fallback;
  };
  const [busy, setBusy] = useState(null);
  const act = async (key, path, body) => {
    setBusy(key);
    try {
      await api(path, { method: "POST", body });
    } finally {
      setBusy(null);
      reloadHome();
    }
  };
  if (!home) return null;
  const waiting = new Set(home.approvals.map((a) => a.group_id));
  const rows = [
    ...home.groups.filter((g) => g.suggested_request).map((g) => <Link key={`suggestion-${g.id}`} to={`/groups/${g.id}`} className="item">
      <div className="grow"><div style={{ fontWeight: 500 }}>{titleFor(g.id, g.title)}</div>
        <div className="small muted">Review proposed terms</div></div><Icon name="chevron-right" />
    </Link>),
    ...(home.questions ?? []).map((q) => <Link key={q.id} to={`/groups/${q.group_id}`} className="item">
      <div className="grow"><div style={{ fontWeight: 500 }}>{titleFor(q.group_id, "Group")}</div>
        <div className="small muted">{q.question}</div></div><Icon name="chevron-right" />
    </Link>),
    ...home.approvals.map((a) => (
      a.unsent ? <Row key={`a-${a.thread_id}`} title={titleFor(a.group_id, a.group_title)} asks="Not sent">
        <button className="btn" disabled={busy === a.thread_id}
            onClick={() => act(a.thread_id, `/api/groups/${a.group_id}/decide`, { proposal_id: a.proposal_id, decision: "approve" })}>Send</button>
      </Row> : <Link key={`a-${a.thread_id}`} to={`/groups/${a.group_id}`} className="item">
        <div className="grow"><div style={{ fontWeight: 500 }}>{titleFor(a.group_id, a.group_title)}</div><div className="small muted">Approve plan</div></div>
        <Icon name="chevron-right" />
      </Link>
    )),
    ...home.reopen.map((r) => (
      <Row key={`r-${r.group_id}`} title={titleFor(r.group_id, r.group_title)} asks="Your information changed · Reopen?">
        <button className="btn" disabled={busy === r.group_id} onClick={() => act(r.group_id, `/api/groups/${r.group_id}/reopen`, { reopen: false })}>Keep</button>
        <button className="btn primary" disabled={busy === r.group_id} onClick={() => act(r.group_id, `/api/groups/${r.group_id}/reopen`, { reopen: true })}>Reopen</button>
      </Row>
    )),
    ...home.lockouts.map((l) => (
      <Row key={`l-${l.group_id}`} title={l.title} asks="Sharing paused">
        <button className="btn" disabled={busy === l.group_id} onClick={() => act(l.group_id, `/api/lockouts/${l.group_id}/reset`)}>Resume</button>
      </Row>
    )),
  ];
  return (
    <div className="stack" style={{ gap: 28 }}>
      <div className="page-head" style={{ marginBottom: 0 }}>
        <h1 className="screen-title">Home</h1>
        <Link to="/new" className="btn primary"><Icon name="plus" />New group</Link>
      </div>
      {(rows.length > 0 || home.confirmations.length > 0) && (
        <section className="section">
          <h3>Needs you</h3>
          {rows.length > 0 && <div className="list">{rows}</div>}
          {home.confirmations.map((c) => <ConfirmCard key={c.thread_id} item={c} domains={domains} onDone={reloadHome} />)}
        </section>
      )}
      <section className="section">
        <h3>Groups</h3>
        {home.groups.length === 0 ? <div className="empty">No groups</div> : (
          <div className="list">
            {home.groups.map((g) => { const summary = groupSummary(g, me.timezone); return (
              <Link key={g.id} to={`/groups/${g.id}`} className={`item ${g.state === "Agreed" ? "agreed-group" : ""}`}>
                <TypeIcon icon={g.icon} />
                <div className="grow">
                  <div className="truncate" style={{ fontWeight: 500 }}>{groupTitle(g, me.id)}</div>
                  {g.state === "Blocked" ? <>
                    <div className="small text-bad group-summary">{summary.action || "No plan found"}</div>
                    {summary.plan && <div className="small muted group-summary">Last plan · {summary.plan}</div>}
                  </> : <>
                    <div className="small muted group-summary">{summary.plan || g.domain_title}</div>
                    {summary.action && <div className="small group-summary text-accent">{summary.action}</div>}
                  </>}
                </div>
                <Status status={groupStatus(g, { waiting: waiting.has(g.id) })} />
                <span className="hide-sm"><Avatars names={g.members.map((m) => m.name)} /></span>
                <span className="small faint hide-sm" style={{ width: 40, textAlign: "right" }}>{relativeTime(g.updated_at)}</span>
              </Link>
            ); })}
          </div>
        )}
      </section>
    </div>
  );
}
