import { useEffect, useState } from "react";

const POLL_MS = 2000;
const laTime = (value) =>
  value ? new Date(value).toLocaleString("en-US", { timeZone: "America/Los_Angeles", dateStyle: "medium", timeStyle: "medium" }) + " LA" : "";

function usePolled(url) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [checkedAt, setCheckedAt] = useState(null);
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
        if (!stopped) { setData(body); setError(null); setCheckedAt(new Date()); }
      } catch (e) {
        if (!stopped) setError(e.message);
      }
    }
    load();
    const timer = setInterval(load, POLL_MS);
    return () => { stopped = true; clearInterval(timer); };
  }, [url]);
  return { data, error, checkedAt };
}

export function SignIn() {
  const [failed, setFailed] = useState(false);
  async function submit(event) {
    event.preventDefault();
    const form = new FormData(event.target);
    const response = await fetch("/api/session", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ owner_id: form.get("owner_id"), password: form.get("password") }),
    });
    if (!response.ok) return setFailed(true);
    const next = new URLSearchParams(window.location.search).get("next") || "/";
    window.location.assign(next.startsWith("/") && !next.startsWith("//") ? next : "/");
  }
  return (
    <main>
      <h1>Sign in as a group member</h1>
      <p className="muted">Group pages are visible to their members only. Use your user name and the password issued at seeding.</p>
      {failed && <p className="banner error">Wrong user or password.</p>}
      <form onSubmit={submit}>
        <p><label>User <input name="owner_id" autoComplete="username" autoFocus /></label></p>
        <p><label>Password <input name="password" type="password" autoComplete="current-password" /></label></p>
        <button type="submit">Sign in</button>
      </form>
    </main>
  );
}

export function GroupList() {
  const { data, error } = usePolled("/api/groups");
  return (
    <main>
      <h1>Groups</h1>
      {data && <p className="muted small">Signed in as {data.viewer}</p>}
      {error && <p className="banner error">Coordinator unreachable: {error}</p>}
      {data?.groups.map((g) => (
        <p key={g.id}><a href={`/groups/${g.id}`}>{g.title}</a> <StatePill state={g.state} /></p>
      ))}
      {data && data.groups.length === 0 && <p className="muted">No groups yet. Run the seed script.</p>}
    </main>
  );
}

function StatePill({ state }) {
  return <span className={`pill state-${state}`}>{state}</span>;
}

function Reasons({ reasons }) {
  if (!reasons?.length) return null;
  return reasons.map((r, i) => <span key={i} className="chip">{r.category}{r.field ? ` · ${r.field}` : ""}</span>);
}

function MemberRow({ member, proposal, purpose, current }) {
  const evaluation = proposal.evaluations.find((e) => e.name === member.name && e.purpose === purpose && !e.late);
  const delivery = proposal.deliveries.find((d) => d.name === member.name && d.purpose === purpose);
  const decision = proposal.decisions.find((d) => d.name === member.name);
  let status = "not requested";
  if (evaluation) status = null;
  else if (delivery?.status === "pending")
    status = delivery.attempts > 0 ? `retrying (attempt ${delivery.attempts + 1}): ${delivery.last_error}` : delivery.task_sent ? "representative is evaluating" : "sending request";
  else if (delivery) status = `${delivery.status}${delivery.last_error ? `: ${delivery.last_error}` : ""}`;
  return (
    <tr>
      <td>{member.name}</td>
      <td>
        {evaluation ? (
          <>
            <span className={`verdict v-${evaluation.verdict}`}>{evaluation.verdict}</span> <Reasons reasons={evaluation.reasons} />
            <div className="muted small">received {laTime(evaluation.received_at)} · A2A task {evaluation.a2a_task_id?.slice(0, 8)}</div>
          </>
        ) : (
          <span className="muted">{status}</span>
        )}
      </td>
      {purpose === "evaluate" && (
        <td>{decision ? <><span className={`decision d-${decision.decision}`}>{decision.decision === "approve" ? "approved" : "rejected"} by owner</span>{!current && <span className="muted"> (stale: no longer counts)</span>}</> : <span className="muted">no owner decision</span>}</td>
      )}
    </tr>
  );
}

function Proposal({ proposal, members, current }) {
  const hasRecheck = proposal.deliveries.some((d) => d.purpose === "recheck");
  return (
    <section className={`card ${current ? "" : "old"}`}>
      <h3>
        Version {proposal.version} <span className="muted">from supplied option {proposal.option_id}</span>{" "}
        <span className={`pill p-${proposal.status}`}>{proposal.status}</span>
      </h3>
      <table className="terms">
        <tbody>
          {Object.entries(proposal.terms).map(([k, v]) => <tr key={k}><td>{k}</td><td>{String(v)}</td></tr>)}
        </tbody>
      </table>
      <p className="muted small">Terms digest {proposal.terms_digest.slice(0, 16)}</p>
      <table className="members">
        <thead><tr><th>Member</th><th>Representative evaluation (recommendation)</th><th>Owner decision</th></tr></thead>
        <tbody>{members.map((m) => <MemberRow key={m.name} member={m} proposal={proposal} purpose="evaluate" current={current} />)}</tbody>
      </table>
      {hasRecheck && (
        <table className="members">
          <thead><tr><th>Member</th><th>Freshness check before agreement</th></tr></thead>
          <tbody>{members.map((m) => <MemberRow key={m.name} member={m} proposal={proposal} purpose="recheck" />)}</tbody>
        </table>
      )}
    </section>
  );
}

export function GroupPage({ groupId }) {
  const { data, error, checkedAt } = usePolled(`/api/groups/${encodeURIComponent(groupId)}`);
  if (!data) return <main>{error ? <p className="banner error">Cannot load group: {error}</p> : <p>Loading group…</p>}</main>;
  const { group, proposals, events } = data;
  const ordered = [...proposals].sort((a, b) => b.version - a.version);
  return (
    <main>
      <p className="banner demo">Demo data: every member is a simulated persona. Signed in as {data.viewer}.</p>
      {error && <p className="banner error">Coordinator unreachable since the last update: {error}</p>}
      <h1>{group.title} <StatePill state={group.state} /></h1>
      <p>{group.purpose}</p>
      <p className="muted small">
        {group.domain_title} · members: {group.members.map((m) => `${m.name} (${m.role})`).join(", ")} · revision round {group.round} of at most {group.limits.max_revision_rounds} · last checked {laTime(checkedAt)}
      </p>
      {group.state === "Blocked" && <p className="banner error">Blocked: {group.blocker} A required member can resume the group with another supplied option or the same terms.</p>}
      {group.state === "AwaitingOwners" && !group.rechecking && <p className="banner info">Waiting for each owner to approve or reject version {group.current_version} on their own approvals page.</p>}
      {group.state === "AwaitingOwners" && group.rechecking && <p className="banner info">All owners approved. Representatives are rechecking version {group.current_version} before it is marked Agreed.</p>}
      {group.state === "Agreed" && <p className="banner ok">Agreed on version {group.current_version}. Agreement does not book or buy anything.</p>}
      {group.state === "Draft" && <p className="banner info">Draft: the organizer has not started the group.</p>}
      {ordered.map((p) => <Proposal key={p.id} proposal={p} members={group.members} current={p.id === group.current_proposal_id} />)}
      {data.context_requests.length > 0 && (
        <section className="card">
          <h3>Context requests</h3>
          <ol className="events">
            {data.context_requests.map((r, i) => (
              <li key={i}>
                <span className="muted small">{laTime(r.at)}</span> {r.asker} asked {r.member}'s representative for {r.item}{r.field ? ` on ${r.field}` : ""}:{" "}
                {r.status === "answered" ? (
                  r.item === "availability"
                    ? (r.answer.busy.length ? `busy ${r.answer.busy.map((b) => `${laTime(b.start)} to ${laTime(b.end)}`).join("; ")}` : "free for the whole window")
                    : (r.answer.limits.length ? r.answer.limits.map((l) => `${r.field} ${l.op} ${JSON.stringify(l.value)}`).join("; ") : "no declared limit")
                ) : <span className="verdict v-objection">{r.status}: {r.reason}</span>}
              </li>
            ))}
          </ol>
        </section>
      )}
      <section className="card">
        <h3>Activity</h3>
        <ol className="events">
          {[...events].reverse().map((e) => (
            <li key={e.seq}>
              <span className="muted small">{laTime(e.at)}</span>{" "}
              {e.kind === "transition" && <><StatePill state={e.from_state} /> → <StatePill state={e.to_state} />{" "}</>}
              {e.text}
            </li>
          ))}
        </ol>
      </section>
    </main>
  );
}
