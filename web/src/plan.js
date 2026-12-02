// What each person's representative has said about the current plan, in plain words.
import { joinNames } from "./conversation.js";
import { DECLINE_REASONS, fieldApplies, reasonText, windowOf } from "./format.js";

// The member's newest on-time check; a recheck replaces the first check.
export function checkOf(proposal, ownerId) {
  return proposal.evaluations.filter((e) => e.owner_id === ownerId && !e.late)
    .sort((a, b) => (a.purpose === "recheck") - (b.purpose === "recheck")).pop();
}

export function memberLine(member, group, proposal, fields, viewerId) {
  if (member.withdrawn) return { text: member.removed ? "Removed" : "Left", tone: "muted" };
  if (!member.joined) return { text: group.state === "Blocked" ? "Not joined" : "Joining", tone: "muted" };
  if (!proposal) return { text: "", tone: "muted" };
  const who = member.owner_id === viewerId ? "you" : member.name;
  const decision = proposal.decisions.find((d) => d.owner_id === member.owner_id);
  const evaluation = checkOf(proposal, member.owner_id);
  const delivery = proposal.deliveries.find((d) => d.owner_id === member.owner_id && d.status !== "done");
  if (group.state === "Agreed") return { text: "Approved", tone: "text-ok" };
  if (evaluation?.skipped) return { text: "Skipped", tone: "muted" };
  if (evaluation?.verdict === "objection") {
    // Only what rules the plan out; a missing amount is not why it fails.
    const reasons = evaluation.reasons.filter((r) => ["hard_requirement", "schedule_conflict"].includes(r.category))
      .map((r) => reasonText(r, fields)).join(", ");
    return { text: reasons || "Doesn't work", tone: "text-bad" };
  }
  if (decision?.decision === "approve") return { text: "Approved", tone: "text-ok" };
  if (decision) {
    const why = decision.reason && decision.reason !== "other" ? DECLINE_REASONS[decision.reason] : "Declined";
    return { text: why, tone: "text-bad" };
  }
  if (delivery?.status === "failed" || (delivery?.attempts > 0 && group.state === "Blocked")) {
    return { text: "Couldn't check", tone: "text-bad" };
  }
  if (delivery?.status === "pending" && delivery.attempts > 0) return { text: "Checking again", tone: "muted", checking: true };
  if ((group.rechecking && delivery?.purpose === "recheck") || (!evaluation && group.state === "Evaluating")) return { text: "Checking…", tone: "muted", checking: true };
  if (!evaluation) return { text: "", tone: "muted" };
  if (evaluation.verdict === "unknown") {
    const missing = evaluation.reasons.find((r) => r.category === "missing_information" && r.field);
    return { text: missing ? reasonText(missing, fields) : "Couldn't confirm", tone: "muted" };
  }
  if (evaluation.verdict === "owner_input_required") {
    return member.owner_id === viewerId ? { text: "Your answer needed", tone: "text-accent" } : { text: "Answering a question", tone: "muted" };
  }
  const soft = evaluation.reasons.map((r) => reasonText(r, fields)).join(", ");
  return { text: soft || `Works for ${who}`, tone: "muted" };
}

const sentence = (text) => /[.!?]$/.test(text) ? text : `${text}.`;

// One sentence from the checks that have come back and the planner's own reason; empty when there is nothing to say.
export function whyLine(group, proposal, viewerId) {
  if (!proposal) return "";
  const members = group.members.filter((m) => !m.withdrawn);
  const checked = members.map((m) => ({ member: m, check: checkOf(proposal, m.owner_id) })).filter((row) => row.check);
  const names = (verdicts, skipped = false) => joinNames(checked
    .filter((row) => verdicts.includes(row.check.verdict) && Boolean(row.check.skipped) === skipped)
    .map((row) => row.member.owner_id === viewerId ? "you" : row.member.name));
  const summary = [];
  if (members.length > 1 && checked.length) {
    if (checked.length < members.length) summary.push(`${checked.length} of ${members.length} checked${group.state === "Evaluating" ? " so far" : ""}`);
    else if (checked.every((row) => row.check.verdict === "acceptable")) summary.push(`Works for all ${members.length} of you`);
    else {
      if (names(["objection"])) summary.push(`Doesn't work for ${names(["objection"])}`);
      if (names(["unknown", "owner_input_required"])) summary.push(`Not sure yet for ${names(["unknown", "owner_input_required"])}`);
      if (names(["objection"], true)) summary.push(`Skipped the answer from ${names(["objection"], true)}`);
    }
  }
  return [...summary, proposal.note?.trim()].filter(Boolean).map(sentence).join(" ");
}

// The plan's start day and time, for a short label.
export function whenLabel(fields, terms, timeZone) {
  const [start] = windowOf(fields) ?? [];
  if (!start || !terms[start.name]) return null;
  const at = new Date(terms[start.name]);
  return {
    day: at.toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric", timeZone }),
    time: at.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit", timeZone }),
  };
}

// Messages to offer in place of a bare decline, from the plan's own fields.
export function changeOptions(fields, terms) {
  const options = [];
  if (windowOf(fields)) options.push(
    { label: "Later", message: "Could we do it later?" },
    { label: "Earlier", message: "Could we do it earlier?" },
    { label: "Another day", message: "Could we pick another day?" });
  if (fields?.some((f) => f.unit === "usd" && fieldApplies(f, terms))) options.push({ label: "Cheaper", message: "Could we make it cheaper?" });
  return options;
}

const SHARE_LABELS = { reason_categories: "your reasons", availability: "your busy times" };

// What the group sees about the viewer, as a list of phrases.
export function sharedItems(shares, fields) {
  if (!shares?.length) return [];
  return [
    "whether a plan works for you",
    ...shares.flatMap((op) => {
      if (SHARE_LABELS[op]) return [SHARE_LABELS[op]];
      const field = op.startsWith("limit:") && fields?.find((f) => f.name === op.slice(6));
      return field ? [`your limit on ${field.label.toLowerCase()}`] : [];
    }),
  ];
}

export const declinedText = (count) => count ? `Declined ${count} ${count === 1 ? "request" : "requests"} for more detail` : "";
