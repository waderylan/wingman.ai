import { formatWhen, ruleText } from "./format.js";

export const STEP_ORDER = ["routine", "must_haves", "preferences", "notes", "sharing", "friends", "review", "preview"];
export const DAY_NAMES = { MO: "Mon", TU: "Tue", WE: "Wed", TH: "Thu", FR: "Fri", SA: "Sat", SU: "Sun" };
const MISSING = { routine: "weekly routine", rules: "rules", friends: "friends" };

// The step to open: the one named in the address, otherwise the first question not yet answered or skipped.
export function currentStep(requested, steps) {
  if (STEP_ORDER.includes(requested)) return requested;
  return steps.find((s) => s.answer == null && !s.skipped)?.id ?? "sharing";
}

export const missingLine = (missing) => {
  const names = missing.map((m) => MISSING[m]);
  return `Add your ${names.length > 1 ? `${names.slice(0, -1).join(", ")} and ${names.at(-1)}` : names[0]}`;
};

export function clockText(value) {
  const [hour, minute] = value.split(":").map(Number);
  return `${hour % 12 || 12}:${String(minute).padStart(2, "0")} ${hour < 12 ? "AM" : "PM"}`;
}

export function repeatText(event) {
  const days = event.days.length === 7 ? "Every day" : event.days.map((d) => DAY_NAMES[d]).join(", ");
  return `${days}, ${clockText(event.start_time)} to ${clockText(event.end_time)}${event.until ? `, until ${event.until}` : ""}`;
}

// Says that an already-timed event repeats, e.g. "Repeats on Wed".
export function repeatNote({ days, until }) {
  return `Repeats ${days.length === 7 ? "every day" : `on ${days.map((d) => DAY_NAMES[d]).join(", ")}`}${until ? `, until ${until}` : ""}`;
}

// The example plan's outcome in the person's terms.
export function outcomeText(example, fields) {
  if (example.works) return "Works for you";
  return example.event ? `Doesn't work: you have ${example.event} then` : `Doesn't work: ${ruleText(example.rule, fields)}`;
}

export const exampleWhen = (example, timeZone) => formatWhen(example.start, example.end, timeZone);

export function sharingLine(sharing) {
  const parts = ["whether a plan works", ...(sharing.reasons ? ["your reasons"] : []), ...(sharing.availability ? ["your busy times"] : [])];
  return `New groups see ${parts.length > 1 ? `${parts.slice(0, -1).join(", ")} and ${parts.at(-1)}` : parts[0]}.`;
}
