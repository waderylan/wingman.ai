import { DECLINE_REASONS, askedText, fieldLabel, formatWhen, planRows, reasonText, ruleText, windowOf } from "./format.js";
import { requestChanges } from "./intake.js";

export const joinNames = (names) => names.length < 3 ? names.join(" and ") : `${names.slice(0, -1).join(", ")} and ${names.at(-1)}`;

export function groupTitle(group, viewer) {
  const invited = (group.members ?? []).filter((m) => m.role !== "organizer").map((m) => m.name);
  const conventional = `${group.domain_title} with ${joinNames(invited)}`;
  if (group.title?.toLowerCase() !== conventional.toLowerCase()) return group.title;
  return `${group.domain_title} with ${joinNames(group.members.filter((m) => m.owner_id !== viewer).map((m) => m.name))}`;
}

export function speakerColors(members) {
  const palette = [216, 158, 28, 285, 344, 188, 78, 252, 8, 127, 47, 315];
  const colors = {}, used = new Set();
  for (const m of [...members].sort((a, b) => a.owner_id.localeCompare(b.owner_id))) {
    for (const role of ["person", "representative"]) {
      const key = `${role}:${m.owner_id}`;
      let slot = [...key].reduce((n, c) => (n * 31 + c.charCodeAt(0)) >>> 0, 7) % palette.length;
      while (used.has(slot) && used.size < palette.length) slot = (slot + 1) % palette.length;
      used.add(slot);
      colors[key] = palette[slot];
    }
  }
  return colors;
}

export function groupCalendarEvents(groups, viewer, calendar = []) {
  const linked = new Set(calendar.filter((e) => e.linked_group).map((e) => e.group_id));
  return groups.filter((g) => g.terms && !["Closed", "Blocked"].includes(g.state) && !(g.state === "Agreed" && linked.has(g.id))).flatMap((g) => {
    const [start, end] = windowOf(g.proposal_fields) ?? [];
    return start && end ? [{ id: `plan-${g.id}`, title: groupTitle(g, viewer),
      start: g.terms[start.name], end: g.terms[end.name],
      display: "auto", editable: false,
      classNames: [g.state === "Agreed" ? "agreed-plan" : "pending-plan"],
      extendedProps: { group: g.id, state: g.state } }] : [];
  });
}

const coordinator = { role: "coordinator", name: "Coordinator", key: "coordinator" };
const representative = (name) => `${name}’s representative`;
const representatives = (names) => names.length === 1 ? representative(names[0]) : `the representatives of ${joinNames(names)}`;
const REFUSAL_REASONS = [[/too many refused/i, "Further requests from this group are declined until you resume sharing."],
  [/too many requests/i, "This group asked too many times."], [/too many plans/i, "This group sent too many similar plans."]];

function refusalText(refusal, fields) {
  const what = refusal.asked.startsWith("evaluate") ? "Declined to check a plan."
    : `Declined a request for your ${askedText(refusal.asked, fields).toLowerCase()}.`;
  return `${what} ${REFUSAL_REASONS.find(([pattern]) => pattern.test(refusal.reason))?.[1] ?? "Not shared with this group."}`;
}
function speaker(member, role = "representative") {
  return member ? { role, name: member.name, owner_id: member.owner_id, key: `${role}:${member.owner_id}` } : coordinator;
}

function planWhen(fields, terms, timeZone) {
  const [start, end] = windowOf(fields) ?? [];
  return start && terms?.[start.name] ? formatWhen(terms[start.name], terms[end.name], timeZone) : "";
}

function decisionText(decision, when) {
  const text = `${decision.decision === "approve" ? "Approved" : "Declined"} the plan${when ? ` for ${when}` : ""}.`;
  return decision.reason && decision.reason !== "other" ? `${text} ${DECLINE_REASONS[decision.reason]}.` : text;
}

function reasonSentence(reason, fields) {
  const label = reason.field && fieldLabel(fields, reason.field).toLowerCase();
  if (reason.category === "hard_requirement" && label) return `The ${label} is the problem.`;
  if (reason.category === "missing_information" && label) return `The ${label} is missing.`;
  return `${reasonText(reason, fields)}.`;
}

function verdictText(e, fields, when) {
  if (e.skipped) return `The organizer skipped ${e.name}'s answer, so this plan counts as not working for them.`;
  let text = ({ acceptable: when ? `No conflicts found for ${when}.` : "No conflicts found.", objection: `This plan doesn't work for ${e.name}.`,
    unknown: `Couldn't confirm this plan for ${e.name} yet.`, owner_input_required: `Waiting for ${e.name} to answer a question.` })[e.verdict] ?? e.verdict;
  const reasons = (e.reasons ?? []).map((r) => reasonSentence(r, fields));
  if (reasons.length) text += ` ${reasons.join(" ")}`;
  if (e.purpose === "recheck") text = `Rechecked the plan. ${text}`;
  if (e.late) text += " This reply came in after the plan changed.";
  return text;
}

const VERDICT_WORDS = { acceptable: "works", objection: "doesn't work", unknown: "couldn't tell" };
const ANSWER_WORDS = { answered: "shared", refused: "declined" };

// The shared record is independent of the viewer. Personal labels are applied only while rendering.
// The viewer's own refused requests (from their representative's log) join the timeline as their representative's lines.
export function groupConversation(data, { refusals = [], viewer, timeZone } = {}) {
  const { group, proposals = [], events = [], planner_asks = [], context_requests = [] } = data;
  const entries = [];
  const byOwner = (id) => group.members.find((m) => m.owner_id === id);
  const byName = (name) => group.members.find((m) => m.name === name);
  const add = (id, at, actor, text, extra = {}) => entries.push({ id, at, actor, text, ...extra });
  for (const message of data.conversation ?? []) {
    add(`message:${message.id}`, message.at, message.role === "owner" ? speaker(byOwner(message.owner_id), "person") : coordinator, message.text,
      { requestDraft: message.request_draft, sources: message.sources });
  }
  // A search that ends at once with no plan never looked for another option; the outcome says it all.
  const endsBlocked = (event) => events.find((next) => next.seq > event.seq && next.from_state === "Revising")?.to_state === "Blocked";
  for (const event of events) {
    if (event.kind === "planning" && event.conversation_hidden) continue;
    if (event.to_state === "Revising" && event.from_state !== "Gathering" && endsBlocked(event)) continue;
    if (["evaluation", "decision", "context_request"].includes(event.kind)) continue;
    if (event.kind === "ask" && planner_asks.length) continue;
    if (event.to_state === "Evaluating") continue;
    let actor = coordinator, text = event.text;
    if (event.to_state === "Blocked") text = event.text || "Something has to change before planning can go on.";
    if (event.from_state === "Draft") {
      actor = speaker(group.members.find((m) => m.role === "organizer"), "person");
      text = "Created the group.";
    } else if (event.kind === "join") {
      actor = speaker(group.members.find((m) => event.text === `${m.name} joined`));
      text = "Joined the group.";
    } else if (event.to_state === "AwaitingOwners") {
      const asked = event.text?.match(/waiting for (.+) to answer a question/)?.[1];
      text = asked ? `Waiting for ${asked} to answer a question before anyone approves.` : "This plan is ready for everyone to approve.";
    } else if (event.to_state === "Agreed") {
      text = "Everyone approved. The plan is set.";
    } else if (event.kind === "reopen") {
      const member = group.members.find((m) => event.text.startsWith(`${m.name}'s`));
      if (member) text = `${member.name}’s information changed after agreement.`;
    } else if (event.from_state === "Gathering" && event.to_state === "Revising") {
      text = "Everyone joined. Finding a plan that works for the group.";
    } else if (event.to_state === "Revising") {
      const changed = group.members.find((m) => event.text?.includes(`${m.name}'s information changed`));
      text = changed ? `${changed.name}’s information changed. Checking the plan again.`
        : event.from_state === "Evaluating" ? "This plan didn't work for everyone. Looking for another option."
        : event.text?.includes("edited the request") ? "The request changed. Finding a plan that works for the group."
        : "Looking for another option.";
    } else if (event.kind === "recheck") {
      text = "Everyone approved. Checking for changes before confirming the plan.";
    }
    if (event.kind === "delivery") {
      const target = group.members.find((m) => event.text.startsWith(`delivery to ${m.name} `));
      text = event.text.includes("personal context changed during evaluation")
        ? "The check stopped because someone's information changed."
        : target ? `Couldn't finish checking with ${target.name}.` : "Couldn't finish planning.";
    }
    const planning = event.kind === "planning" && event.strategy_id
      ? { strategy_id: event.strategy_id,
          steps: (data.planning?.steps ?? []).filter((step) => step.strategy_id === event.strategy_id
            && (!event.proposal_id || !step.proposal_id || step.proposal_id === event.proposal_id)) }
      : {};
    add(`event:${event.seq}`, event.at, actor, text, { sources: event.sources, details: { event: event.kind, ...event, ...planning } });
  }
  for (const p of proposals) {
    // A new version with unchanged terms is a repeat check, not another plan to read.
    const repeated = proposals.some((earlier) => earlier.id === p.predecessor_id && earlier.terms_digest
      && earlier.terms_digest === p.terms_digest);
    const when = planWhen(group.proposal_fields, p.terms, timeZone);
    const strategyIds = new Set((data.planning?.steps ?? [])
      .filter((step) => step.proposal_id === p.id).map((step) => step.strategy_id).filter(Boolean));
    const planning = events.filter((event) => event.kind === "planning" && strategyIds.has(event.strategy_id)
      && (!event.proposal_id || event.proposal_id === p.id));
    if (!repeated) add(`plan:${p.id}`, p.created_at, coordinator, p.predecessor_id ? "Here's an updated plan." : "Here's a plan.", { proposal: p,
      details: { proposal_id: p.id, version: p.version, status: p.status, terms_digest: p.terms_digest,
        ...(planning.length ? { planning: { events: planning,
          steps: (data.planning?.steps ?? []).filter((step) => strategyIds.has(step.strategy_id)
            && (!step.proposal_id || step.proposal_id === p.id)) } } : {}) } });
    for (const purpose of ["evaluate", "recheck"]) {
      const deliveries = p.deliveries.filter((d) => d.purpose === purpose);
      if (!deliveries.length) continue;
      const at = deliveries.map((d) => d.created_at).filter(Boolean).sort()[0] ?? p.created_at;
      add(`request:${p.id}:${purpose}`, at, coordinator,
        `${purpose === "recheck" ? "Checking for changes with" : "Checking whether this plan works for"} ${joinNames(deliveries.map((d) => d.name))}.`,
        { exchange: `Coordinator asked ${representatives(deliveries.map((d) => d.name))} ${purpose === "recheck" ? "to check for changes" : "to check this plan"}`,
          details: { type: "EvaluateProposal", purpose,
          group_id: group.id, proposal_id: p.id, proposal_version: p.version, terms: p.terms,
          deliveries: deliveries.map(({ owner_id, ...d }) => d) } });
    }
    for (const e of p.evaluations) {
      add(`evaluation:${p.id}:${e.owner_id ?? e.name}:${e.purpose}`, e.received_at,
        speaker(byOwner(e.owner_id) ?? byName(e.name)), verdictText(e, group.proposal_fields, when),
        { exchange: `${representative(e.name)} answered${e.purpose === "recheck" ? " the recheck" : ""}: ${e.skipped ? "skipped by the organizer" : VERDICT_WORDS[e.verdict] ?? `needs ${e.name} to review`}`,
          details: { type: "Evaluation", proposal_id: p.id,
          proposal_version: p.version, ...e } });
    }
    for (const d of p.decisions) {
      add(`decision:${p.id}:${d.owner_id ?? d.name}`, d.at, speaker(byOwner(d.owner_id) ?? byName(d.name), "person"),
        decisionText(d, when),
        { details: { proposal_id: p.id, proposal_version: p.version, ...d } });
    }
  }
  for (const ask of planner_asks) {
    const item = ask.item === "availability" ? "busy times" : `limit on ${fieldLabel(group.proposal_fields, ask.field).toLowerCase()}`;
    add(`ask:${ask.id}`, ask.requested_at ?? ask.at, coordinator, `Asked ${ask.member} for their ${item}.`,
      { exchange: `Coordinator asked ${representative(ask.member)} for ${item}`,
        details: { type: "RequestContext", group_id: group.id, item: ask.item, field: ask.field } });
    if (ask.at) add(`answer:${ask.id}`, ask.at, speaker(byOwner(ask.owner_id) ?? byName(ask.member)),
      ask.status === "answered" ? sharedAnswerText(ask, group.proposal_fields, timeZone) : ask.status === "refused" ? `Declined to share ${item}.` : `Couldn't share ${item}.`,
      { exchange: `${representative(ask.member)} answered: ${ANSWER_WORDS[ask.status] ?? "couldn't answer"}`,
        details: { status: ask.status, ...ask.answer } });
  }
  for (const ask of context_requests) {
    const item = ask.item === "availability" ? "busy times" : `limit on ${fieldLabel(group.proposal_fields, ask.field).toLowerCase()}`;
    add(`member-ask:${ask.id}`, ask.at, speaker(byOwner(ask.asker_id) ?? byName(ask.asker), "person"),
      `Asked ${ask.member} for their ${item}.`, { exchange: `${ask.asker} asked ${representative(ask.member)} for ${item}`, details: {
        type: "RequestContext", group_id: group.id, item: ask.item, field: ask.field,
        window_start: ask.window_start, window_end: ask.window_end } });
    if (ask.answered_at) add(`member-answer:${ask.id}`, ask.answered_at, speaker(byOwner(ask.owner_id) ?? byName(ask.member)),
      ask.status === "answered" ? sharedAnswerText(ask, group.proposal_fields, timeZone) : ask.status === "refused" ? `Declined to share ${item}.` : `Couldn't share ${item}.`,
      { exchange: `${representative(ask.member)} answered: ${ANSWER_WORDS[ask.status] ?? "couldn't answer"}`,
        details: { status: ask.status, reason: ask.reason, ...ask.answer } });
  }
  const mine = byOwner(viewer);
  for (const refusal of mine ? refusals.filter((r) => r.group_id === group.id) : []) {
    add(`refused:${refusal.at}:${refusal.asked}`, new Date(refusal.at * 1000).toISOString(), speaker(mine),
      refusalText(refusal, group.proposal_fields), { guardrail: true });
  }
  const sorted = entries.sort((a, b) => new Date(a.at) - new Date(b.at) || a.id.localeCompare(b.id));
  return sorted.reduce((visible, entry) => {
    const previous = visible.at(-1);
    if (entry.details?.event === "reopen" && previous?.details?.event === "reopen"
        && entry.text === previous.text) {
      const events = [...(previous.details.events ?? [previous.details]), entry.details];
      visible[visible.length - 1] = { ...entry, repeatCount: events.length,
        details: { event: "reopen", events } };
    } else visible.push(entry);
    return visible;
  }, []);
}

// Why a group is stopped, as one paragraph in the viewer's terms. `note` is the viewer's own private note
// behind their objection.
export function blockedText(group, viewer, note) {
  const me = group.members.find((m) => m.owner_id === viewer);
  const organizer = group.members.find((m) => m.role === "organizer");
  let reason = (group.blocker ?? "").trim();
  for (const verb of ["can't", "can"]) {
    if (me) reason = reason.replaceAll(`${me.name} ${verb} `, `You ${verb} `);
  }
  const parts = [reason && !/[.!?]$/.test(reason) ? `${reason}.` : reason];
  if (note) parts.unshift(`Your private note “${note.title}” says “${note.quote.trim()}”`);
  if (organizer.owner_id !== viewer && ["no_plan", "information", "planning_limit"].includes(group.blocker_kind)
    && !group.blocker?.includes(organizer.name)) parts.push(`Waiting for ${organizer.name} to change the request.`);
  return parts.filter(Boolean).join(" ");
}

// Whether this member's representative last answered the current plan by asking for its person.
export function ownerInputNeeded(group, proposal, ownerId) {
  if (!proposal || !["Evaluating", "AwaitingOwners"].includes(group.state)) return false;
  const mine = proposal.evaluations.filter((e) => e.owner_id === ownerId && !e.late);
  const latest = mine.reduce((best, e) => !best || e.received_at >= best.received_at ? e : best, null);
  return latest?.verdict === "owner_input_required";
}

// Who must answer a question before the plan can move on, as the viewer reads it; null when nobody must.
export function questionStatus(group, proposal, viewer) {
  const asked = group.members.filter((m) => !m.withdrawn && ownerInputNeeded(group, proposal, m.owner_id));
  if (!asked.length) return null;
  if (asked.some((m) => m.owner_id === viewer)) return "Your answer is needed.";
  return `Waiting for ${joinNames(asked.map((m) => m.name))} to answer a question.`;
}

// What an open suggested change means for the viewer; null when none is open.
export function suggestionStatus(group, viewer) {
  const suggestion = group.open_suggestion;
  if (!suggestion) return null;
  const organizer = group.members.find((m) => m.role === "organizer");
  const author = group.members.find((m) => m.owner_id === suggestion.suggested_by);
  if (organizer.owner_id !== viewer) {
    return `Waiting for ${organizer.name} to apply ${author?.owner_id === viewer ? "your" : "a suggested"} change.`;
  }
  if (author?.owner_id === viewer) return "Your change is ready to apply.";
  return author ? `${author.name} suggested a change.` : "A change is suggested.";
}

// The open suggestion's saved draft and, when it moves the time, the new window.
export function suggestedChange(data, timeZone) {
  const id = data.group.open_suggestion?.id;
  const draft = id && (data.conversation ?? []).find((m) => m.request_draft?.id === id)?.request_draft;
  if (!draft) return null;
  const row = requestChanges(data.group, draft.request, timeZone).find((r) => r.key === "when");
  return { draft, when: row?.before ? row.value : "" };
}

// The step a working group is on, from the shared state already polled; null when there is nothing to say.
export function progressLabel(data, viewer) {
  const { group, proposals = [], planner_asks = [] } = data;
  const who = (member) => member.owner_id === viewer ? "you" : member.name;
  if (group.state === "Gathering") {
    const waiting = group.members.filter((m) => !m.withdrawn && !m.joined);
    return waiting.length ? `Waiting for ${joinNames(waiting.map(who))} to join` : null;
  }
  if (group.state === "Revising") {
    const ask = planner_asks.at(-1);
    if (ask?.status === "pending") {
      const member = group.members.find((m) => m.owner_id === ask.owner_id);
      const item = ask.item === "availability" ? "busy times" : `limit on ${fieldLabel(group.proposal_fields, ask.field).toLowerCase()}`;
      return member?.owner_id === viewer ? `Asking your representative for your ${item}` : `Asking ${ask.member} for their ${item}`;
    }
    return proposals.length ? "Making a new plan" : "Making a plan";
  }
  const proposal = proposals.find((p) => p.id === group.current_proposal_id);
  if (!proposal || !(group.state === "Evaluating" || (group.state === "AwaitingOwners" && group.rechecking))) return null;
  const purpose = group.rechecking ? "recheck" : "evaluate";
  const answered = new Set(proposal.evaluations.filter((e) => e.purpose === purpose && !e.late).map((e) => e.owner_id));
  const waiting = proposal.deliveries.filter((d) => d.purpose === purpose && !answered.has(d.owner_id)
    && group.members.some((m) => m.owner_id === d.owner_id && !m.withdrawn))
    .map((d) => group.members.find((m) => m.owner_id === d.owner_id) ?? { name: d.name });
  if (!waiting.length) return null;
  if (waiting.length > 1) return `Waiting on checks from ${joinNames(waiting.map(who))}`;
  return waiting[0].owner_id === viewer ? "Waiting on your check" : `Waiting on ${waiting[0].name}’s check`;
}

export function waitingText(group, proposal) {
  if (group.state !== "AwaitingOwners" || group.rechecking || !proposal) return null;
  const approved = new Set(proposal.decisions.filter((d) => d.decision === "approve").map((d) => d.owner_id ?? d.name));
  const waiting = group.members.filter((m) => m.required && !approved.has(m.owner_id) && !approved.has(m.name));
  return waiting.length ? `Waiting for ${joinNames(waiting.map((m) => m.name))} to approve.` : null;
}

function sharedAnswerText(ask, fields, timeZone) {
  const answer = ask.answer ?? {};
  if (ask.item === "availability") {
    if (!Array.isArray(answer.busy)) return "No busy times shared.";
    const busy = answer.busy;
    return busy.length ? busy.map((window) => `Busy ${formatWhen(window.start, window.end, timeZone)}.`).join(" ") : "No busy times in that window.";
  }
  if (!Array.isArray(answer.limits)) return "No limit shared.";
  const limits = answer.limits;
  return limits.length ? `Limit: ${limits.map((limit) => ruleText({ field: ask.field, ...limit }, fields)).join(", ")}.` : "No limit on this.";
}

// The plan's time and its first short detail (usually the place), for one-line summaries.
export function groupSummary(group, timeZone) {
  const rows = group.terms ? planRows(group.proposal_fields, group.terms, timeZone).filter((r) => r.value) : [];
  const when = rows.find((r) => r.key === "when")?.value ?? "";
  const place = rows.find((r) => r.key !== "when" && r.value.length <= 60)?.value ?? "";
  const plan = [when, place].filter(Boolean).join(", ");
  const waiting = group.waiting_on ?? [];
  const action = group.blocker || (waiting.length ? `Waiting for ${joinNames(waiting.map((m) => typeof m === "string" ? m : m.name))}` : "");
  return { when, place, plan, action };
}
