import { useEffect, useState } from "react";
import { avatarHue, formatValue, planRows, reasonText } from "./format.js";
import { icon } from "./icons.js";

const POLL_MS = 2000;
const clock = (value) => (value ? new Date(value).toLocaleString("en-US", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit", second: "2-digit" }) : "");

function usePolled(url) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  useEffect(() => {
    let stopped = false;
    async function load() {
      try {
        const response = await fetch(url);
        if (response.status === 401) {
          window.location.assign(`/login?next=${encodeURIComponent(window.location.pathname)}`);
          return;
        }
        if (!response.ok) throw new Error((await response.json().catch(() => ({}))).detail || `${response.status} ${response.statusText}`);
        const body = await response.json();
        if (!stopped) { setData(body); setError(null); }
      } catch (e) {
        if (!stopped) setError(e.message);
      }
    }
    load();
    const timer = setInterval(load, POLL_MS);
    return () => { stopped = true; clearInterval(timer); };
  }, [url]);
  return { data, error };
}

function Avatar({ name, size = "" }) {
  return <span className={`avatar ${size}`} style={{ "--hue": avatarHue(name) }} aria-hidden="true">{name[0]}</span>;
}

const Icon = ({ name }) => <span className="icon-box" dangerouslySetInnerHTML={{ __html: icon(name) }} />;

const Dots = () => <span className="dots"><i /><i /><i /></span>;

function names(list, viewer, total) {
  const words = list.map((n) => (n === viewer ? "you" : n)).sort((a, b) => (a === "you" ? -1 : b === "you" ? 1 : 0));
  if (words.length <= 2) return words.join(" and ");
  return words.length === total ? "everyone" : `${words[0]}, ${words[1]}, and ${words.length - 2} more`;
}

function TopBar({ title, viewer, offline }) {
  return (
    <header className="topbar">
      <a href="/" className="title" style={{ color: "inherit" }}>{title}</a>
      <div className="row">
        {offline && <span className="badge wait">Reconnecting <Dots /></span>}
        <span className="demo">Demo data</span>
        {viewer && <Avatar name={viewer} size="sm" />}
      </div>
    </header>
  );
}

export function SignIn() {
  const [failed, setFailed] = useState(false);
  async function submit(event) {
    event.preventDefault();
    setFailed(false);
    const form = new FormData(event.target);
    const response = await fetch("/api/session", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ owner_id: form.get("owner_id").trim().toLowerCase(), password: form.get("password") }),
    });
    if (!response.ok) return setFailed(true);
    const next = new URLSearchParams(window.location.search).get("next") || "/";
    window.location.assign(next.startsWith("/") && !next.startsWith("//") ? next : "/");
  }
  return (
    <main className="signin">
      <form onSubmit={submit}>
        <span className="mark" aria-hidden="true" />
        <h1>Sign in</h1>
        <input className={`field ${failed ? "error" : ""}`} name="owner_id" aria-label="Name" placeholder="Name" autoComplete="username" autoFocus required />
        <input className={`field ${failed ? "error" : ""}`} name="password" type="password" aria-label="Password" placeholder="Password" autoComplete="current-password" required />
        <button className="btn primary" type="submit">Continue</button>
        <span className="demo">Demo data</span>
      </form>
    </main>
  );
}

const STATE_BADGE = {
  Draft: ["", "Not started"], Gathering: ["info", "Checking"], Evaluating: ["info", "Checking"], Revising: ["info", "Checking"],
  AwaitingOwners: ["wait", "Waiting"], Agreed: ["ok", "Agreed"], Blocked: ["bad", "Stuck"], Closed: ["", "Closed"],
};

export function GroupList() {
  const { data, error } = usePolled("/api/groups");
  return (
    <>
      <TopBar title="Groups" viewer={data?.viewer} offline={!!error} />
      <main className="page stack">
        {data?.groups.map((g) => {
          const [tone, text] = STATE_BADGE[g.state] ?? ["", g.state];
          return (
            <a key={g.id} href={`/groups/${g.id}`} className="card row" style={{ color: "inherit" }}>
              <Avatar name={g.title} />
              <span className="grow" style={{ fontWeight: 600 }}>{g.title}</span>
              <span className={`badge ${tone}`}>{text}</span>
            </a>
          );
        })}
        {data && data.groups.length === 0 && <p className="empty">No groups</p>}
      </main>
    </>
  );
}

const current = (purpose, member) => (e) => e.name === member.name && e.purpose === purpose && !e.late;

// The agent's recommendation and the owner's own decision on the current version, kept apart.
function memberStatus(member, proposal, group) {
  if (!proposal) return { badge: member.role === "organizer" ? ["info", "Organizer"] : null };
  const evaluation = proposal.evaluations.find(current("evaluate", member));
  const recheck = proposal.evaluations.find(current("recheck", member));
  const decision = proposal.decisions.find((d) => d.name === member.name);
  const purpose = group.rechecking ? "recheck" : "evaluate";
  const delivery = proposal.deliveries.find((d) => d.name === member.name && d.purpose === purpose);
  const answer = group.rechecking ? recheck : evaluation;
  const reasons = (answer?.reasons ?? []).map((r) => reasonText(r, group.proposal_fields)).join(", ");
  let agent = null;
  if (answer?.verdict === "objection") agent = { tone: "bad", text: reasons || "Objected" };
  else if (decision || group.state !== "AwaitingOwners") agent = null;
  else if (answer?.verdict === "acceptable") agent = { tone: "soft", text: reasons ? `Looks good. ${reasons}` : "Looks good" };
  else if (answer) agent = { tone: "soft", text: "Needs their input" };

  let badge;
  if (decision?.decision === "reject") badge = ["bad", <><Icon name="x" />Declined</>];
  else if (decision && answer?.verdict === "objection") badge = ["bad", <><Icon name="x" />Objected</>];
  else if (decision && group.rechecking && !recheck && delivery?.status !== "failed") badge = ["ok", <><Icon name="check" />Approved <Dots /></>];
  else if (decision) badge = ["ok", <><Icon name="check" />Approved</>];
  else if (answer?.verdict === "objection") badge = ["bad", <><Icon name="x" />Objected</>];
  else if (answer && group.state === "AwaitingOwners") badge = ["wait", "Waiting"];
  else if (answer) badge = ["info", "Looks good"];
  else if (delivery?.status === "failed") badge = ["bad", "Agent offline"];
  else if (delivery?.attempts > 0) badge = ["wait", <>Agent offline, retrying <Dots /></>];
  else if (delivery) badge = ["info", <>Checking <Dots /></>];
  else badge = ["", "Not asked"];
  return { badge, agent };
}

function headline(data, proposal) {
  const { group, viewer } = data;
  const me = group.members.find((m) => m.name === viewer);
  const required = group.members.filter((m) => m.required);
  const version = group.current_version ? `Version ${group.current_version}` : "";
  switch (group.state) {
    case "Draft":
      return { tone: "", glyph: <Icon name="circle" />, title: "Not started yet", action: me?.role === "organizer" && ["start", "Start"] };
    case "AwaitingOwners": {
      if (group.rechecking) return { tone: "info", glyph: <Dots />, title: "Everyone approved", sub: "Final check with each agent" };
      const waiting = required.filter((m) => !proposal?.decisions.some((d) => d.name === m.name)).map((m) => m.name);
      return { tone: "wait", glyph: <Icon name="clock" />, title: `Waiting for ${names(waiting, viewer, required.length)} to approve`, sub: version };
    }
    case "Agreed":
      return { tone: "ok", glyph: <Icon name="check" />, title: "Agreed", sub: version };
    case "Blocked":
      return { tone: "bad", glyph: <Icon name="alert" />, title: group.blocker.split(". ")[0].replace(/\.$/, ""),
               action: me?.required && ["resume", "Try again"] };
    case "Closed":
      return { tone: "", glyph: <Icon name="circle" />, title: "Closed", sub: "" };
    default:
      return { tone: "info", glyph: <Dots />, title: "Checking with everyone's agents", sub: version };
  }
}

// Start (organizer, Draft) and resume with the current terms (required member, Blocked): existing coordinator actions.
function Action({ groupId, action }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  async function run() {
    setBusy(true);
    setError(null);
    const response = await fetch(`/api/groups/${encodeURIComponent(groupId)}/${action[0]}`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: "{}",
    });
    if (!response.ok) {
      setError((await response.json().catch(() => ({}))).detail || response.statusText);
      setBusy(false);
    }
  }
  return (
    <div className="actions">
      <button type="button" onClick={run} disabled={busy}>{busy ? <Dots /> : action[1]}</button>
      {error && <p className="small why">{error}</p>}
    </div>
  );
}

function Hero({ data, proposal }) {
  const h = headline(data, proposal);
  return (
    <section className="card">
      <div className="hero">
        <span className={`glyph ${h.tone}`}>{h.glyph}</span>
        <div className="grow">
          <h1>{h.title}</h1>
          {h.sub && <p>{h.sub}</p>}
        </div>
      </div>
      {h.action && <Action key={data.group.state} groupId={data.group.id} action={h.action} />}
    </section>
  );
}

export function Plan({ fields, terms }) {
  return (
    <dl className="plan">
      {planRows(fields, terms).map((r) => (
        <div key={r.key} className={r.key}><dt>{r.label}</dt><dd>{r.value}</dd></div>
      ))}
    </dl>
  );
}

function People({ group, proposal }) {
  return (
    <section className="card people">
      {group.members.map((m) => {
        const { badge, agent } = memberStatus(m, proposal, group);
        return (
          <div key={m.name} className="person">
            <Avatar name={m.name} />
            <div className="grow">
              <div className="name">{m.name}</div>
              {agent && <div className={`why ${agent.tone === "soft" ? "soft" : ""}`}>{agent.text}</div>}
            </div>
            {badge && <span className={`badge ${badge[0]}`}>{badge[1]}</span>}
          </div>
        );
      })}
    </section>
  );
}

// The first version in full, later versions by what changed from the version before; the time window counts as one
// value, shown by its start.
function versionLine(proposal, previous, fields) {
  const end = fields.find((f) => f.role === "window_end");
  const shown = fields.filter((f) => f !== end);
  const value = (f, terms) => formatValue(f, terms[f.name]) + (f.role === "window_start" && end ? `|${terms[end.name]}` : "");
  const changed = previous ? shown.filter((f) => value(f, previous.terms) !== value(f, proposal.terms)) : shown;
  const line = (list) => list.map((f) => formatValue(f, proposal.terms[f.name])).join(" · ");
  if (changed.length) return line(changed);
  return <><span className="recheck" title="Same plan, checked again" aria-label="Same plan, checked again"><Icon name="recheck" /></span> {line(shown)}</>;
}

function versionOutcome(proposal, isCurrent, group) {
  if (proposal.status === "agreed") return ["ok", "Agreed"];
  if (isCurrent && group.rechecking) return ["info", "Final check"];
  if (isCurrent) return STATE_BADGE[group.state] ?? ["", group.state];
  if (proposal.decisions.some((d) => d.decision === "reject")) return ["bad", "Declined"];
  if (proposal.evaluations.some((e) => !e.late && e.verdict === "objection")) return ["bad", "Objected"];
  return proposal.agreed_at ? ["", "Was agreed"] : ["", "Replaced"];
}

function History({ proposals, group }) {
  const ordered = [...proposals].sort((a, b) => b.version - a.version);
  const byId = Object.fromEntries(proposals.map((p) => [p.id, p]));
  return (
    <section className="card history">
      {ordered.map((p) => {
        const [tone, text] = versionOutcome(p, p.id === group.current_proposal_id, group);
        const why = p.evaluations
          .filter((e) => !e.late && e.verdict === "objection")
          .map((e) => `${e.name}: ${e.reasons.map((r) => reasonText(r, group.proposal_fields)).join(", ") || "objected"}`);
        return (
          <div key={p.id} className="version">
            <span className="v">v{p.version}</span>
            <div className="grow">
              <div className="summary">{versionLine(p, byId[p.predecessor_id], group.proposal_fields)}</div>
              {why.map((w) => <div key={w} className="reasons">{w}</div>)}
            </div>
            <span className={`badge ${tone}`}>{text}</span>
          </div>
        );
      })}
    </section>
  );
}

function Details({ data }) {
  const { group, proposals, events, context_requests: requests } = data;
  return (
    <details className="more">
      <summary><Icon name="chevron" />Details</summary>
      <div className="card log">
        <div>State {group.state} · revision round {group.round} of {group.limits?.max_revision_rounds}</div>
        {group.blocker && <div>Blocker: {group.blocker}</div>}
        {[...proposals].sort((a, b) => b.version - a.version).map((p) => (
          <div key={p.id}>
            <h4>Version {p.version} ({p.status}), supplied option {p.option_id}</h4>
            <div>Terms {JSON.stringify(p.terms)}</div>
            <div>Terms digest {p.terms_digest}</div>
            <ol>
              {p.evaluations.map((e, i) => (
                <li key={`e${i}`}>
                  {e.name} {e.purpose}: {e.verdict}
                  {e.reasons.length > 0 && ` (${e.reasons.map((r) => r.category + (r.field ? ` on ${r.field}` : "")).join(", ")})`}
                  {e.late && " [late]"} · A2A task {e.a2a_task_id} · context revision {e.context_revision} · {clock(e.received_at)}
                </li>
              ))}
              {p.decisions.map((d, i) => <li key={`d${i}`}>{d.name} owner decision: {d.decision} · {clock(d.at)}</li>)}
              {p.deliveries.map((d, i) => (
                <li key={`o${i}`}>Delivery to {d.name} ({d.purpose}): {d.status}, attempts {d.attempts}{d.last_error ? `, ${d.last_error}` : ""}</li>
              ))}
            </ol>
          </div>
        ))}
        {requests.length > 0 && (
          <>
            <h4>Context requests</h4>
            <ol>
              {requests.map((r, i) => (
                <li key={i}>
                  {clock(r.at)} {r.asker} asked {r.member}'s representative for {r.item}{r.field ? ` on ${r.field}` : ""}:{" "}
                  {r.status === "answered" ? (
                    r.item === "availability"
                      ? (r.answer.busy.length ? `busy ${r.answer.busy.map((b) => `${clock(b.start)} to ${clock(b.end)}`).join("; ")}` : "free for the whole window")
                      : (r.answer.limits.length ? r.answer.limits.map((l) => `${r.field} ${l.op} ${JSON.stringify(l.value)}`).join("; ") : "no declared limit")
                  ) : `${r.status}: ${r.reason}`}
                </li>
              ))}
            </ol>
          </>
        )}
        <h4>Activity</h4>
        <ol>
          {[...events].reverse().map((e) => (
            <li key={e.seq}>{clock(e.at)} {e.kind === "transition" && `${e.from_state} → ${e.to_state}: `}{e.text}</li>
          ))}
        </ol>
      </div>
    </details>
  );
}

export function GroupPage({ groupId }) {
  const { data, error } = usePolled(`/api/groups/${encodeURIComponent(groupId)}`);
  if (!data) {
    return (
      <>
        <TopBar title="" offline={!!error} />
        <main className="page stack">
          {error ? <p className="card">{error}</p> : <section className="card" style={{ height: 120 }} />}
        </main>
      </>
    );
  }
  const { group, proposals } = data;
  const proposal = proposals.find((p) => p.id === group.current_proposal_id);
  return (
    <>
      <TopBar title={group.title} viewer={data.viewer} offline={!!error} />
      <main className="page stack">
        <Hero data={data} proposal={proposal} />
        {proposal && <section className="card"><Plan fields={group.proposal_fields} terms={proposal.terms} /></section>}
        <People group={group} proposal={proposal} />
        {proposals.length > 1 && <History proposals={proposals} group={group} />}
        <Details data={data} />
      </main>
    </>
  );
}
