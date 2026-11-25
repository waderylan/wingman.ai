export function resultTarget(change) {
  const record = change.record;
  if (change.kind === "event") {
    if (change.action === "deleted" || !record?.start) return "/calendar";
    const query = new URLSearchParams({ date: record.start });
    if (record.uid) query.set("event", record.uid);
    return `/calendar?${query}`;
  }
  if (change.kind === "note") return change.action !== "deleted" && record?.id ? `/notes/${record.id}` : "/notes";
  if (change.kind === "rule") {
    const type = record?.domain ?? record?.preference?.domain;
    return type ? `/rules?type=${encodeURIComponent(type)}` : "/rules";
  }
  return null;
}

export function visibleChatEntry(entry) {
  return entry.role === "owner" || Boolean(entry.text) || entry.changes?.some((c) => !c.pending) || Boolean(entry.notices?.length);
}

export function noticeGroup(text, groups) {
  const matches = groups.filter((group) => text.startsWith(`${group.title} ·`));
  return matches.length === 1 ? matches[0] : null;
}
