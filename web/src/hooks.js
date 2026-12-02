import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api.js";

export function usePoll(path, seconds) {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const alive = useRef(true);
  const reload = useCallback(async () => {
    if (!path) return;
    try {
      const value = await api(path);
      if (alive.current) { setData(value); setError(null); }
    } catch (e) {
      if (alive.current) setError(e);
    }
  }, [path]);
  useEffect(() => {
    alive.current = true;
    reload();
    const timer = seconds ? setInterval(() => document.visibilityState === "visible" && reload(), seconds * 1000) : null;
    return () => { alive.current = false; clearInterval(timer); };
  }, [reload, seconds]);
  return { data, error, reload };
}

export function useStartContext(ownerId, calendar = true) {
  const [context, setContext] = useState({ users: [], events: [] });
  useEffect(() => {
    let alive = true;
    const start = new Date().toISOString();
    const end = new Date(Date.now() + 9 * 86400000).toISOString();
    Promise.all([
      api("/api/users").then((d) => d.users.filter((u) => u.id !== ownerId)).catch(() => []),
      calendar ? api(`/api/calendar?start=${encodeURIComponent(start)}&end=${encodeURIComponent(end)}`).then((d) => d.events ?? []).catch(() => []) : [],
    ]).then(([users, events]) => { if (alive) setContext({ users, events }); });
    return () => { alive = false; };
  }, [ownerId, calendar]);
  return context;
}
