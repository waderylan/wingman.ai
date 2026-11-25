export function requestMissing(domain, form, users) {
  if (!domain || !form.title?.trim() || !form.invitees?.length) return true;
  if (form.invitees.some((id) => !users.some((u) => u.id === id))) return true;
  return domain.request_fields.some((f) => {
    if (!f.required) return false;
    const value = form.values?.[f.name];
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
      values[f.name] = null;
    }
  }
  return { domain: form.domain, title: form.title.trim(), values, details: form.details ?? "", invitees: form.invitees };
}

export function choiceText(choice, money) {
  return typeof choice === "object" ? `${choice.value} · ${choice.price == null || choice.price === "" ? "Cost unknown" : money(choice.price)}` : choice;
}

export function inclusiveDate(value, timeZone, latest = false) {
  if (!value) return "";
  const date = new Date(new Date(value).getTime() - (latest ? 1 : 0));
  return date.toLocaleDateString("en-CA", { timeZone, year: "numeric", month: "2-digit", day: "2-digit" });
}
