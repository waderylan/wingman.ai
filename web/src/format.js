// Plain-language text for proposal terms and evaluation reasons, shared by the group page and the
// owner pages. Field names, labels, and units come from the group's domain configuration.

export const humanize = (value) => {
  const text = String(value).replace(/_/g, " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
};

export const avatarHue = (name) => [...name].reduce((h, c) => (h * 31 + c.charCodeAt(0)) % 360, 7);

export const fieldLabel = (fields, name) => fields?.find((f) => f.name === name)?.label ?? humanize(name);

export function formatValue(field, value, timeZone) {
  if (value === null || value === undefined) return "";
  if (field?.type === "datetime") {
    return new Date(value).toLocaleString("en-US", {
      weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit", timeZone,
    });
  }
  if (field?.type === "number" && field.unit === "usd") {
    return new Intl.NumberFormat("en-US", {
      style: "currency", currency: "USD", maximumFractionDigits: Number.isInteger(value) ? 0 : 2,
    }).format(value);
  }
  if (field?.type === "enum") return humanize(value);
  return String(value);
}

export function formatWhen(start, end, timeZone) {
  const s = new Date(start), e = new Date(end);
  const day = (d) => d.toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric", timeZone });
  const time = (d, zone) => d.toLocaleTimeString("en-US", {
    hour: "numeric", minute: "2-digit", timeZone, ...(zone ? { timeZoneName: "short" } : {}),
  });
  if (day(s) === day(e)) return `${day(s)}, ${time(s)} - ${time(e, true)}`;
  return `${day(s)}, ${time(s)} - ${day(e)}, ${time(e, true)}`;
}

const windowOf = (fields) => {
  const start = fields?.find((f) => f.role === "window_start");
  const end = fields?.find((f) => f.role === "window_end");
  return start && end ? [start, end] : null;
};

// One row per field to show, with the time window's two fields joined into one "When" row.
export function planRows(fields, terms, timeZone) {
  const window = windowOf(fields);
  const rows = window
    ? [{ key: "when", label: "When", value: formatWhen(terms[window[0].name], terms[window[1].name], timeZone) }]
    : [];
  for (const field of fields ?? []) {
    if (window?.includes(field) || !(field.name in terms)) continue;
    rows.push({ key: field.name, label: field.label ?? humanize(field.name), value: formatValue(field, terms[field.name], timeZone) });
  }
  return rows;
}

// Rows whose value differs from the previous version's terms, with the old value.
export function changedRows(fields, previous, terms, timeZone) {
  if (!previous) return null;
  const before = Object.fromEntries(planRows(fields, previous, timeZone).map((r) => [r.key, r.value]));
  return planRows(fields, terms, timeZone)
    .filter((r) => before[r.key] !== r.value)
    .map((r) => ({ ...r, before: before[r.key] }));
}

export function reasonText(reason, fields) {
  const label = reason.field ? fieldLabel(fields, reason.field) : null;
  switch (reason.category) {
    case "schedule_conflict":
      return "Busy at that time";
    case "hard_requirement":
      return label ? `${label} breaks a must-have` : "Breaks a must-have";
    case "soft_preference":
      return label ? `Would prefer a different ${label.toLowerCase()}` : "Not their first choice";
    case "missing_information":
      return label ? `Needs more information on ${label.toLowerCase()}` : "Needs more information";
    default:
      return humanize(reason.category);
  }
}

const OPS = { "<=": "≤", "<": "<", ">=": "≥", ">": ">", "==": "is", "!=": "is not", in: "is one of", not_in: "is not one of" };

// The rule a structured preference enforces, e.g. "Fee per person ≤ $10"; a preference without a field is its text.
export function ruleText(preference, fields) {
  if (!preference.field) return preference.text;
  const field = fields?.find((f) => f.name === preference.field);
  const value = Array.isArray(preference.value)
    ? preference.value.map((v) => formatValue(field, v)).join(", ")
    : formatValue(field, preference.value);
  return `${fieldLabel(fields, preference.field)} ${OPS[preference.op] ?? preference.op} ${value}`;
}

// What a refused request asked for, from the owner's representative request log.
export function askedText(asked, fields) {
  if (asked === "availability") return "Your free and busy times";
  if (asked.startsWith("limit:")) return `Your limit on ${fieldLabel(fields, asked.slice(6)).toLowerCase()}`;
  const version = asked.match(/^evaluate version (\d+)$/);
  return version ? `A check of version ${version[1]}` : asked;
}
