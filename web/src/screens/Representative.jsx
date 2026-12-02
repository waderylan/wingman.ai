import { useEffect, useRef, useState } from "react";
import { api } from "../api.js";
import { isConnected } from "../nav.js";
import { useApp } from "../context.js";
import { Avatar, Menu } from "../components/controls.jsx";
import { navigate } from "../navigation.jsx";
import { ConnectSteps } from "./Connect.jsx";
import "./Setup.css";

function SwitchDialog({ onClose }) {
  const dialog = useRef(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => { dialog.current?.showModal(); }, []);
  const swap = async () => {
    setBusy(true);
    setError("");
    try {
      await api("/api/representative/switch", { method: "POST" });
      window.location.assign("/setup?step=routine");
    } catch (err) {
      setError(err.message);
      setBusy(false);
    }
  };
  return <dialog ref={dialog} className="calendar-editor" aria-label="Set one up here"
    onCancel={(e) => { e.preventDefault(); if (!busy) onClose(); }}>
    <div className="calendar-editor-head"><h2 className="grow">Set one up here</h2></div>
    <div className="calendar-editor-body">
      {error && <p className="small text-bad" role="alert">{error}</p>}
      <div className="calendar-editor-actions">
        <span className="grow" />
        <button type="button" className="btn" disabled={busy} onClick={onClose}>Cancel</button>
        <button type="button" className="btn primary" disabled={busy} onClick={swap}>Switch</button>
      </div>
    </div>
  </dialog>;
}

// The avatar in the top bar. A connected account's opens a menu to reconnect or switch; a hosted one has nothing to open.
export function AccountAvatar() {
  const { me } = useApp();
  const [switching, setSwitching] = useState(false);
  if (!isConnected(me)) return <Avatar name={me.name} />;
  return <>
    <Menu label={me.name} className="avatar-button" trigger={<Avatar name={me.name} />} items={[
      { label: "Reconnect", onSelect: () => navigate("/reconnect") },
      { label: "Set one up here", onSelect: () => setSwitching(true) },
    ]} />
    {switching && <SwitchDialog onClose={() => setSwitching(false)} />}
  </>;
}

export function ReconnectPage() {
  const { reloadMe } = useApp();
  const connected = async (connectId) => {
    await api("/api/representative/reconnect", { method: "POST", body: { connect_id: connectId } });
    await reloadMe();
    navigate("/");
  };
  return <ConnectSteps reconnect onConnected={connected} onBack={() => navigate("/")} />;
}
