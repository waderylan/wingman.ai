const validToken = (value) => /^[a-f0-9]{32}$/.test(value ?? "");
const transferKey = (owner, token) => `home-start:${owner}:${token}`;
export const startDraftKey = (owner, token) => `group-draft:${owner}:start:${token}`;

const same = (left, right) => JSON.stringify(left) === JSON.stringify(right);

export function groupCreationOperation(previous, request) {
  return previous ?? { operation_id: crypto.randomUUID(), request: structuredClone(request) };
}

export function restoreIntakeComposer(draft, message) {
  return { ...draft, composer: draft.composer || message };
}

export function mergeIntakeDraft(current, reply, acknowledged = null) {
  const submitted = acknowledged && Object.hasOwn(acknowledged, "request")
    && same(current.request ?? null, acknowledged.request)
    && same(current.date_only ?? [], acknowledged.date_only ?? []);
  const preserve = Boolean(current.requestDirty && !submitted);
  return { ...current, id: reply.draft_id,
    request: preserve ? current.request : reply.request ?? current.request,
    ready: preserve ? current.ready : reply.ready,
    missing: preserve ? current.missing : reply.missing ?? [],
    date_only: preserve ? current.date_only : reply.date_only ?? [],
    requestDirty: preserve };
}

// Adds the friends chosen on Home to a new draft's request, once: the draft marks that it has taken them.
export function seedInvitees(draft, invitees, domain) {
  if (!invitees.length || draft.inviteesSeeded) return draft;
  const request = draft.request ?? { domain, title: "", values: {}, details: "", invitees: [] };
  return { ...draft, inviteesSeeded: true, requestDirty: true,
    request: { ...request, invitees: [...new Set([...request.invitees, ...invitees])] } };
}

export function readStart(owner, token) {
  if (!validToken(token)) return null;
  try {
    const value = JSON.parse(sessionStorage.getItem(transferKey(owner, token)));
    return value?.owner === owner && value.token === token ? value : null;
  } catch { return null; }
}

export function startFromHome(owner, intent, message = "", webSearch = false, invitees = []) {
  if (!["plan", "ideas", "message", "check"].includes(intent)) throw new Error("Unknown start");
  const activeKey = `home-start-active:${owner}:${intent}`;
  const active = readStart(owner, sessionStorage.getItem(activeKey));
  let value = active?.message === message && active.web_search === webSearch && !active.completed
    && same(active.invitees ?? [], invitees) ? active : null;
  if (!value) {
    const token = crypto.randomUUID().replaceAll("-", "");
    value = { owner, token, intent, message, web_search: webSearch, invitees, operation_id: crypto.randomUUID(), at: Date.now() };
    sessionStorage.setItem(transferKey(owner, token), JSON.stringify(value));
    sessionStorage.setItem(activeKey, token);
  }
  return `${intent === "check" ? "/chat" : "/new"}?start=${value.token}`;
}

export function completeStart(owner, token) {
  const value = readStart(owner, token);
  if (value) sessionStorage.setItem(transferKey(owner, token), JSON.stringify({ ...value, completed: true }));
}

export function getHomeDraft(owner) {
  const drafts = [];
  try {
  for (let i = 0; i < sessionStorage.length; i++) {
    const key = sessionStorage.key(i);
    if (key !== `group-draft:${owner}` && !key.startsWith(`group-draft:${owner}:start:`)) continue;
    try {
      const draft = JSON.parse(sessionStorage.getItem(key));
      const token = key.split(":start:")[1];
      const start = token ? readStart(owner, token) : null;
      if (token && (!start || start.completed)) continue;
      if (!draft || !(draft.turns?.length || draft.request || draft.composer)) continue;
      drafts.push({ url: token ? `/new?start=${token}` : "/new", title: draft.request?.title || "Continue planning", at: draft.updatedAt ?? start?.at ?? 0 });
    } catch { /* An unavailable draft does not replace another conversation. */ }
  }
  } catch { return null; }
  return drafts.sort((a, b) => b.at - a.at)[0] ?? null;
}
