// Wall-clock times in a named time zone, for date-time inputs ("2030-01-08T17:00") and ISO strings with offsets.

function offsetMinutes(instant, timeZone) {
  const parts = Object.fromEntries(new Intl.DateTimeFormat("en-US", {
    timeZone, hourCycle: "h23", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit",
  }).formatToParts(instant).map((p) => [p.type, p.value]));
  const asUtc = Date.UTC(parts.year, parts.month - 1, parts.day, parts.hour, parts.minute, parts.second);
  return Math.round((asUtc - instant.getTime()) / 60000);
}

const pad = (n) => String(Math.abs(n)).padStart(2, "0");

// "2030-01-08T17:00" read in timeZone -> "2030-01-08T17:00:00-08:00".
export function zonedIso(local, timeZone) {
  if (!local) return "";
  const guess = new Date(`${local.length === 16 ? `${local}:00` : local}Z`);
  let offset = offsetMinutes(guess, timeZone);
  offset = offsetMinutes(new Date(guess.getTime() - offset * 60000), timeZone);
  const sign = offset < 0 ? "-" : "+";
  return `${local.slice(0, 16)}:00${sign}${pad(Math.trunc(offset / 60))}:${pad(offset % 60)}`;
}

// An ISO instant -> "2030-01-08T17:00" in timeZone.
export function toLocalInput(iso, timeZone) {
  if (!iso) return "";
  const instant = new Date(iso);
  const shifted = new Date(instant.getTime() + offsetMinutes(instant, timeZone) * 60000);
  return shifted.toISOString().slice(0, 16);
}
