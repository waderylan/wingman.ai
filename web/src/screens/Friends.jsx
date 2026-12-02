import { useState } from "react";
import { api } from "../api.js";
import { Avatar } from "../components/controls.jsx";
import { usePoll } from "../hooks.js";
import "./Friends.css";

function Person({ person, note, children }) {
  return <div className="item friend-row">
    <Avatar name={person.name} size="lg" />
    <div className="grow"><div className="friend-name">{person.name}</div><div className="small muted">{note}</div></div>
    <div className="row">{children}</div>
  </div>;
}

export function FriendsPage() {
  const { data, error, reload } = usePoll("/api/friends", 5);
  const [username, setUsername] = useState("");
  const [busy, setBusy] = useState(null);
  const [confirming, setConfirming] = useState(null);
  const [notice, setNotice] = useState(null);
  const run = async (key, task) => {
    setBusy(key);
    setNotice(null);
    try {
      return await task();
    } catch (error) {
      setNotice({ error: true, text: error.message });
    } finally {
      setBusy(null);
      reload();
    }
  };
  const add = async (event) => {
    event.preventDefault();
    const result = await run("add", () => api("/api/friends/requests", { method: "POST", body: { username } }));
    if (!result) return;
    setUsername("");
    setNotice({ text: result.status === "accepted" ? `You and ${result.friend.name} are friends.` : `Request sent to ${result.friend.name}.` });
  };
  const accept = (person) => run(person.id, () => api(`/api/friends/${person.id}/accept`, { method: "POST" }));
  const remove = (person) => run(person.id, async () => { await api(`/api/friends/${person.id}`, { method: "DELETE" }); setConfirming(null); });
  if (!data) return error ? <p role="alert" className="text-bad">{error.message}</p> : null;
  return <div className="friends-page">
    <h1>Friends</h1>
    <form className="friends-add" onSubmit={add}>
      <input className="input" aria-label="Username" placeholder="Add a friend by username" autoComplete="off" autoCapitalize="none"
        maxLength={64} value={username} onChange={(event) => setUsername(event.target.value)} />
      <button className="btn primary" disabled={!username.trim() || busy === "add"}>Add</button>
    </form>
    {notice && <p role={notice.error ? "alert" : "status"} className={notice.error ? "text-bad" : ""}>{notice.text}</p>}
    {data.incoming.length > 0 && <section className="friends-section" aria-labelledby="friends-requests">
      <h2 id="friends-requests">Requests</h2>
      <div className="list">{data.incoming.map((person) => <Person key={person.id} person={person} note="Wants to be friends">
        <button className="btn" disabled={busy === person.id} onClick={() => remove(person)}>Decline</button>
        <button className="btn primary" disabled={busy === person.id} onClick={() => accept(person)}>Accept</button>
      </Person>)}</div>
    </section>}
    {data.outgoing.length > 0 && <section className="friends-section" aria-labelledby="friends-sent">
      <h2 id="friends-sent">Sent</h2>
      <div className="list">{data.outgoing.map((person) => <Person key={person.id} person={person} note="Waiting for a reply">
        <button className="btn" disabled={busy === person.id} onClick={() => remove(person)}>Cancel</button>
      </Person>)}</div>
    </section>}
    <section className="friends-section" aria-labelledby="friends-list">
      <h2 id="friends-list">Your friends</h2>
      {data.friends.length === 0
        ? <p className="friends-empty">No friends yet.</p>
        : <div className="list">{data.friends.map((person) => confirming === person.id
          ? <Person key={person.id} person={person} note={`Remove ${person.name}? Groups you share stay as they are.`}>
            <button className="btn" disabled={busy === person.id} onClick={() => setConfirming(null)}>Keep</button>
            <button className="btn danger" disabled={busy === person.id} onClick={() => remove(person)}>Remove</button>
          </Person>
          : <Person key={person.id} person={person} note={person.id}>
            <button className="btn ghost" onClick={() => setConfirming(person.id)}>Remove</button>
          </Person>)}</div>}
    </section>
  </div>;
}
