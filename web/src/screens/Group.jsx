import { useState } from "react";
import { api } from "../api.js";
import { useApp } from "../context.js";
import { usePoll } from "../hooks.js";
import { GroupView } from "./GroupView.jsx";

export function GroupPage({ groupId }) {
  const { me, home, reloadHome } = useApp();
  const { data, error, reload } = usePoll(`/api/groups/${groupId}`, 2);
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState("");
  if (error?.status === 403 || error?.status === 404) return <div className="empty">Not found</div>;
  if (!data) return error ? <div className="empty">Could not load this group</div> : null;
  const onAction = async (action, body) => {
    setBusy(true);
    setActionError("");
    try {
      await api(`/api/groups/${groupId}/${action}`, { method: "POST", body });
    } catch (e) {
      setActionError(e.message);
    } finally {
      setBusy(false);
      reload();
      reloadHome();
    }
  };
  return <GroupView key={groupId} data={data} me={me} home={home} busy={busy} error={actionError || (error && "Connection lost. Reconnecting…")}
    onAction={onAction} onReload={reload} />;
}
