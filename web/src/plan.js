// What each person's representative has said about the current plan, in plain words.
import { DECLINE_REASONS, fieldApplies, reasonText, windowOf } from "./format.js";

// The member's newest on-time check; a recheck replaces the first check.
export function checkOf(proposal, ownerId) {
  return proposal.evaluations.filter((e) => e.owner_id === ownerId && !e.late)
    .sort((a, b) => (a.purpose === "recheck") - (b.purpose === "recheck")).pop();
}

export function memberLine(member, group, proposal, fields, viewerId) {
  if (!member.joined) return { text: group.state === "Blocked" ? "Not joined" : "Joining", tone: "muted" };
  if (!proposal) return { text: "", tone: "muted" };
  const who = member.owner_id === viewerId ? "you" : member.name;
  const decision = proposal.decisions.find((d) => d.owner_id === member.owner_id);
  const evaluation = checkOf(proposal, member.owner_id);
  const delivery = proposal.deliveries.find((d) => d.owner_id === member.owner_id && d.status !== "done");
  if (group.state === "Agreed") return { text: "Approved", tone: "text-ok" };
  if (evaluation?.verdict === "objection") {
    const reasons = evaluation.reasons.filter((r) => r.category !== "soft_preference").map((r) => reasonText(r, fields)).join(", ");
    return { text: reasons || "Doesn't work", tone: "text-bad" };
  }
  if (decision?.decision === "approve") return { text: "Approved", tone: "text-ok" };
  if (decision) {
    const why = decision.reason && decision.reason !== "other" ? DECLINE_REASONS[decision.reason] : "Declined";
    return { text: why, tone: "text-bad" };
  }
  if (delivery && (delivery.attempts > 0 || delivery.status === "failed")) return { text: "Couldn't check", tone: "text-bad" };
  if ((group.rechecking && delivery?.purpose === "recheck") || (!evaluation && group.state === "Evaluating")) return { text: "Checking…", tone: "muted", checking: true };
  if (!evaluation) return { text: "", tone: "muted" };
  if (evaluation.verdict === "unknown") return { text: "Couldn't confirm", tone: "muted" };
  if (evaluation.verdict === "owner_input_required") return { text: "Reviewing", tone: "muted" };
  const soft = evaluation.reasons.map((r) => reasonText(r, fields)).join(", ");
  return { text: soft || `Works for ${who}`, tone: "muted" };
}

const sentence = (text) => /[.!?]$/.test(text) ? text : `${text}.`;

// One sentence from the checks that have come back and the planner's own reason; empty when there is nothing to say.
export function whyLine(group, proposal) {
  if (!proposal) return "";
  const members = group.members.filter((m) => !m.withdrawn);
  const checks = members.map((m) => checkOf(proposal, m.owner_id)).filter(Boolean);
  const fine = checks.filter((c) => c.verdict === "acceptable").length;
  let count = "";
  if (members.length > 1 && checks.length) {
    if (checks.length < members.length) count = `Checked with ${checks.length} of ${members.length}${group.state === "Evaluating" ? " so far" : ""}`;
    else count = fine === members.length ? `Works for all ${members.length} of you` : `Works for ${fine} of ${members.length}`;
  }
  return [count && sentence(count), proposal.note?.trim() && sentence(proposal.note.trim())].filter(Boolean).join(" ");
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

const SHARE_LABELS = { reason_categories: "reasons", availability: "busy times" };

// What the viewer's representative shares with the group, as a list of phrases.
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
