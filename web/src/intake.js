import { fieldApplies, formatMoney, formatValue, formatWhen } from "./format.js";

export function requestMissing(domain, form, users) {
  if (!domain || !form.title?.trim() || !form.invitees?.length) return true;
  if (form.invitees.some((id) => !users.some((u) => u.id === id))) return true;
  return domain.request_fields.some((f) => {
    if (!f.required) return false;
    const value = form.values?.[f.name];
    if (domain.research?.choices_field === f.name && form.values?.[domain.research.context_field]) return false;
    if (f.type === "number" && f.unit === "usd" && f.sets) return false;
    if (value == null || value === "") return true;
    if (f.type === "list") return !value.length || value.some((c) => f.prices ? !c.value?.trim() : !c);
    return false;
  });
}

export function requestBody(form, domain) {
  const values = { ...form.values };
  for (const f of domain.request_fields) {
    if (f.prices && Array.isArray(values[f.name])) {
      values[f.name] = values[f.name].map((choice) => ({ value: choice.value.trim(),
        price: choice.price === "" || choice.price == null ? null : Number(choice.price) }));
    } else if (f.unit === "usd" && f.sets && (values[f.name] === "" || values[f.name] == null)) {
      if (f.required || Object.hasOwn(values, f.name) && values[f.name] === null) values[f.name] = null;
      else delete values[f.name];
    } else if (!f.required && f.type === "string" && values[f.name] === "") {
      delete values[f.name];
    }
  }
  const research = form.research;
  return { domain: form.domain, title: form.title.trim(), values, details: form.details ?? "", invitees: form.invitees,
    ...(research ? { research } : {}) };
}

export function choiceText(choice, money) {
  return typeof choice === "object" ? `${choice.value} · ${choice.price == null || choice.price === "" ? "Cost unknown" : money(choice.price)}` : choice;
}

export function inclusiveDate(value, timeZone, latest = false) {
  if (!value) return "";
  const date = new Date(new Date(value).getTime() - (latest ? 1 : 0));
  return date.toLocaleDateString("en-CA", { timeZone, year: "numeric", month: "2-digit", day: "2-digit" });
}

export function requestFieldApplies(field, proposalFields, values) {
  const term = proposalFields.find((candidate) => candidate.name === field.sets);
  return !term?.applicable_when || !(term.applicable_when.field in values) || fieldApplies(term, values);
}

export function requestRows(group, timeZone) {
  const { request, request_fields: fields, proposal_fields: proposalFields } = group;
  const values = request.values;
  const rows = [];
  const earliest = fields.find((f) => f.role === "window_earliest");
  const latest = fields.find((f) => f.role === "window_latest");
  if (earliest && latest && values[earliest.name] && values[latest.name]) {
    rows.push({ key: "when", label: "Between", value: formatWhen(values[earliest.name], values[latest.name], timeZone) });
  }
  for (const field of fields) {
    const value = values[field.name];
    if (!requestFieldApplies(field, proposalFields, values)) continue;
    if (value === undefined || value === "" || field === earliest || field === latest || (Array.isArray(value) && !value.length)) continue;
    const target = proposalFields.find((p) => p.name === field.choices_for);
    const text = Array.isArray(value)
      ? value.map((c) => (typeof c === "object" ? choiceText(c, formatMoney) : formatValue(target, c))).join(", ")
      : field.unit === "minutes" ? `${value} min` : formatValue(field, value, timeZone);
    if (text) rows.push({ key: field.name, label: field.label, value: text });
  }
  return rows;
}

export function requestChanges(group, request, timeZone) {
  const rows = (value) => [
    { key: "title", label: "Title", value: value.title },
    ...requestRows({ ...group, request: value }, timeZone),
    ...(value.details ? [{ key: "details", label: "Details", value: value.details }] : []),
    { key: "research", label: "Public search", value: !value.research?.enabled ? "Off"
      : value.research.allow_new_options ? "Find options" : "Check sources" },
  ];
  const before = new Map(rows(group.request).map((row) => [row.key, row]));
  const after = rows(request).map((row) => ({ ...row, before: before.get(row.key)?.value !== row.value ? before.get(row.key)?.value : null }));
  const present = new Set(after.map((row) => row.key));
  return [...after, ...[...before.values()].filter((row) => !present.has(row.key)).map((row) => ({ ...row, before: row.value, value: "Removed" }))];
}
