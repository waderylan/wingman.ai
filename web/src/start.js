const validToken = (value) => /^[a-f0-9]{32}$/.test(value ?? "");
const transferKey = (owner, token) => `home-start:${owner}:${token}`;
export const startDraftKey = (owner, token) => `group-draft:${owner}:start:${token}`;

const same = (left, right) => JSON.stringify(left) === JSON.stringify(right);

export function groupCreationOperation(previous, request) {
  return previous ?? { operation_id: crypto.randomUUID(), request: structuredClone(request) };
}

// The setup chat's id rides along so the service can link the chat to the group it created.
export function groupCreationBody(operation, draftId) {
  return { ...operation.request, operation_id: operation.operation_id, ...(draftId ? { draft_id: draftId } : {}) };
}

export function restoreIntakeComposer(draft, message) {
  return { ...draft, composer: draft.composer || message };
}

// People are edited as idempotent adds and removes, so the person's and the model's changes combine instead of overwriting.
export function applyPeople(invitees, changes, skip = {}) {
  const next = invitees.filter((id) => skip[id] || !changes.remove?.includes(id));
  for (const id of changes.add ?? []) if (!skip[id] && !next.includes(id)) next.push(id);
  return next;
}

// A people change can make a draft ready or not; any other missing fact or open question keeps it not ready.
function settleReady(draft, request, isComplete) {
  const others = (draft.missing ?? []).filter((label) => label !== "People");
  const onlyPeople = draft.ready || ((draft.missing ?? []).length > 0 && !others.length);
  return { ready: Boolean(onlyPeople && isComplete(request)),
    missing: request.invitees.length ? others : [...others, "People"] };
}

// The person's own add or remove. It is remembered until the next message so a reply in flight cannot undo it.
export function editPeople(draft, change, id, domain, isComplete) {
  const request = draft.request ?? { domain, title: "", values: {}, details: "", invitees: [] };
  const invitees = applyPeople(request.invitees, { [change]: [id] });
  if (same(invitees, request.invitees)) return draft;
  const next = { ...request, invitees };
  return { ...draft, request: next, peopleEdits: { ...draft.peopleEdits, [id]: change }, ...settleReady(draft, next, isComplete) };
}

const withoutPeople = (request) => request && { ...request, invitees: undefined };

export function mergeIntakeDraft(current, reply, acknowledged = null, isComplete = () => true) {
  const submitted = acknowledged && Object.hasOwn(acknowledged, "request")
    && same(withoutPeople(current.request ?? null), withoutPeople(acknowledged.request))
    && same(current.date_only ?? [], acknowledged.date_only ?? []);
  if (current.requestDirty && !submitted) return { ...current, id: reply.draft_id };
  const operation = acknowledged?.operation_id;
  const fresh = Boolean(operation) && current.peopleFrom !== operation;
  if (!reply.request || !current.request) {
    return { ...current, id: reply.draft_id, request: reply.request ?? current.request, ready: reply.ready,
      missing: reply.missing ?? [], date_only: reply.date_only ?? [], requestDirty: false,
      ...(fresh ? { peopleFrom: operation, peopleEdits: {} } : {}) };
  }
  const changes = fresh ? reply.people_changes ?? {} : {};
  const request = { ...reply.request, invitees: applyPeople(current.request.invitees, changes, current.peopleEdits) };
  const merged = { ...current, id: reply.draft_id, request, ready: reply.ready, missing: reply.missing ?? [],
    date_only: reply.date_only ?? [], requestDirty: false, ...(fresh ? { peopleFrom: operation, peopleEdits: {} } : {}) };
  return same(request.invitees, reply.request.invitees) ? merged : { ...merged, ...settleReady(merged, request, isComplete) };
}

// Adds the friends chosen on Home to a new draft's request, once: the draft marks that it has taken them.
export function seedInvitees(draft, invitees, domain) {
  if (!invitees.length || draft.inviteesSeeded) return draft;
  const request = draft.request ?? { domain, title: "", values: {}, details: "", invitees: [] };
  return { ...draft, inviteesSeeded: true, request: { ...request, invitees: applyPeople(request.invitees, { add: invitees }) } };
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
