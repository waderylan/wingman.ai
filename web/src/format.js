// Plain-language text for plans, reasons, rules, and group status.

export const humanize = (value) => {
  const text = String(value).replace(/_/g, " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
};

export const avatarHue = (name) => [...name].reduce((h, c) => (h * 31 + c.charCodeAt(0)) % 360, 7);

// One of the six group colors, stable for a group id.
export const groupTone = (id) => `g${[...String(id)].reduce((h, c) => (h * 31 + c.charCodeAt(0)) % 997, 7) % 6}`;

export function webSources(sources = []) {
  const seen = new Set();
  return (Array.isArray(sources) ? [...sources] : []).sort((a, b) => (Date.parse(b?.retrieved_at) || 0) - (Date.parse(a?.retrieved_at) || 0)).filter((source) => {
    try {
      const url = new URL(source.url);
      const key = `${url.href}:${source.candidate ?? ""}:${source.quote ?? ""}:${source.price_quote ?? ""}`;
      if (!["http:", "https:"].includes(url.protocol) || url.username || url.password || seen.has(key)) return false;
      seen.add(key);
      return true;
    } catch { return false; }
  });
}

export const fieldLabel = (fields, name) => fields?.find((f) => f.name === name)?.label ?? humanize(name);

export function formatMoney(value) {
  if (value == null) return "Unknown";
  return new Intl.NumberFormat("en-US", {
    style: "currency", currency: "USD", maximumFractionDigits: Number.isInteger(value) ? 0 : 2,
  }).format(value);
}

export function formatValue(field, value, timeZone) {
  if (value === null && field?.unit === "usd") return "Unknown";
  if (value === null || value === undefined) return "";
  if (field?.type === "datetime") {
    return new Date(value).toLocaleString("en-US", {
      weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit", timeZone,
    });
  }
  if (field?.type === "number" && field.unit === "usd") return formatMoney(value);
  if (field?.type === "enum") return humanize(value);
  return String(value);
}

export function formatWhen(start, end, timeZone) {
  const s = new Date(start), e = new Date(end);
  const day = (d) => d.toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric", timeZone });
  const time = (d, zone) => d.toLocaleTimeString("en-US", {
    hour: "numeric", minute: "2-digit", timeZone, ...(zone ? { timeZoneName: "short" } : {}),
  });
  if (day(s) === day(e)) return `${day(s)}, ${time(s)} – ${time(e, true)}`;
  return `${day(s)}, ${time(s)} – ${day(e)}, ${time(e, true)}`;
}

export const windowOf = (fields) => {
  const start = fields?.find((f) => f.role === "window_start");
  const end = fields?.find((f) => f.role === "window_end");
  return start && end ? [start, end] : null;
};

export const fieldApplies = (field, terms) => !field.applicable_when
  || field.applicable_when.values.includes(terms[field.applicable_when.field]);

// "About $60–$75 (estimate)", or "About $65 (estimate)" when both ends agree.
export const estimateText = (field, { low, high }) =>
  `About ${low === high ? formatValue(field, low) : `${formatValue(field, low)}–${formatValue(field, high)}`} (estimate)`;

// One row per field to show, with the time window's two fields joined into one "When" row.
export function planRows(fields, terms, timeZone) {
  const estimates = terms[(fields ?? []).find((f) => f.type === "estimates")?.name] ?? {};
  const window = windowOf(fields);
  const rows = window
    ? [{ key: "when", label: "When", value: formatWhen(terms[window[0].name], terms[window[1].name], timeZone) }]
    : [];
  // A plan that excludes spending shows its cost as Free in place of the spending scope.
  const free = (fields ?? []).filter((f) => f.unit === "usd" && f.applicable_when
    && f.applicable_when.field in terms && !fieldApplies(f, terms));
  for (const field of fields ?? []) {
    if (window?.includes(field) || field.type === "estimates" || free.some((f) => f.applicable_when.field === field.name)) continue;
    const isFree = free.includes(field);
    if (!isFree && (!(field.name in terms) || !fieldApplies(field, terms))) continue;
    const estimate = terms[field.name] == null ? estimates[field.name] : null;
    rows.push({ key: field.name, label: field.label ?? humanize(field.name),
      value: isFree ? "Free" : estimate ? estimateText(field, estimate) : formatValue(field, terms[field.name], timeZone) });
  }
  return rows;
}

// Plan rows with the previous version's value for each row that changed.
export function changedRows(fields, previous, terms, timeZone) {
  const before = previous ? Object.fromEntries(planRows(fields, previous, timeZone).map((r) => [r.key, r.value])) : {};
  return planRows(fields, terms, timeZone).map((r) => ({
    ...r, before: previous && before[r.key] !== r.value ? before[r.key] : null,
  }));
}

export const DECLINE_REASONS = { day: "Can't make that day", time: "Can't make that time", other: "Another reason" };

export function reasonText(reason, fields) {
  const label = reason.field ? fieldLabel(fields, reason.field) : null;
  switch (reason.category) {
    case "schedule_conflict":
      return "Busy then";
    case "tentative_conflict":
      return "Tentative then";
    case "hard_requirement":
      return label ? `Can't accept this ${label.toLowerCase()}` : "Can't accept this plan";
    case "soft_preference":
      return label ? `Prefers other ${label.toLowerCase()}` : "Prefers another option";
    case "missing_information":
      return label ? `Needs the ${label.toLowerCase()}` : "Needs more information";
    default:
      return humanize(reason.category);
  }
}

const OPS = { "<=": "≤", "<": "<", ">=": "≥", ">": ">", "==": "is", "!=": "is not", in: "is one of", not_in: "is not one of" };

// The rule a structured preference enforces, e.g. "Fee per person ≤ $10"; a preference without a field is its text.
export function ruleText(preference, fields) {
  const scope = preference.scope?.trim();
  const scoped = (text) => scope && !text.toLowerCase().includes(scope.toLowerCase()) ? `${scope}: ${text}` : text;
  if (!preference.field) return scoped(preference.text);
  const field = fields?.find((f) => f.name === preference.field);
  const valueText = (v) => field?.type === "enum" ? humanize(v).toLowerCase() : formatValue(field, v);
  const value = Array.isArray(preference.value)
    ? preference.value.map(valueText).join(", ")
    : valueText(preference.value);
  return scoped(`${fieldLabel(fields, preference.field)} ${OPS[preference.op] ?? preference.op} ${value}`);
}

// What a refused request asked for, from the owner's representative request log.
export function askedText(asked, fields) {
  if (asked === "availability") return "Busy times";
  if (asked.startsWith("limit:")) return `Limit on ${fieldLabel(fields, asked.slice(6)).toLowerCase()}`;
  const version = asked.match(/^evaluate version (\d+)$/);
  return version ? "Plan check" : asked;
}

// A group's status as a tone and a few words, from its shared state.
export function groupStatus(group, me) {
  const required = (group.members ?? []).length;
  switch (group.state) {
    case "Gathering": {
      const joined = (group.members ?? []).filter((m) => m.joined).length;
      return { tone: "", text: `${joined} of ${required} joined` };
    }
    case "Revising":
      return { tone: "", text: "Planning" };
    case "Evaluating":
      return { tone: "", text: group.checked != null ? `Checked ${group.checked} of ${required}` : "Checking" };
    case "AwaitingOwners":
      if (group.rechecking) return { tone: "", text: "Rechecking" };
      if (me?.waiting) return { tone: "accent", text: "Your turn" };
      return { tone: "accent", text: group.waitingOn ? `Waiting on ${group.waitingOn}` : "Waiting" };
    case "Agreed":
      return { tone: "ok", text: "Agreed" };
    case "Blocked":
      if (group.blocker_kind === "planner") return { tone: "warn", text: "Stopped" };
      if (group.blocker_kind === "planning_limit") return { tone: "warn", text: "Stopped" };
      if (group.blocker_kind === "information") return { tone: "warn", text: "Needs details" };
      if (group.blocker_kind === "offline") return { tone: "warn", text: "Unavailable" };
      if (group.blocker_kind === "join") return { tone: "warn", text: "Not joined" };
      return { tone: "bad", text: "No plan" };
    case "Closed":
      return { tone: "", text: "Closed" };
    default:
      return { tone: "", text: group.state };
  }
}

export const PLAN_STEPS = ["Invited", "Finding a time", "Waiting on approvals", "Locked in"];

// Where a group is on PLAN_STEPS (index), or null once it is closed.
export function planStep(group) {
  if (group.state === "Closed") return null;
  if (group.state === "Agreed") return 3;
  if (group.state === "AwaitingOwners") return 2;
  if (group.state === "Gathering" || group.state === "Draft") return 0;
  if (group.state === "Blocked") return (group.members ?? []).every((m) => m.joined) ? 1 : 0;
  return 1;
}

export function relativeTime(value) {
  const seconds = (Date.now() - new Date(value).getTime()) / 1000;
  if (seconds < 60) return "now";
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}h`;
  return new Date(value).toLocaleDateString("en-US", { month: "short", day: "numeric" });
}


export function domainOf(domains, id) {
  return domains?.find((d) => d.id === id);
}
