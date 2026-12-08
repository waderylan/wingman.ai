// Starting points built from the owner's own calendar, groups and people.
import { joinNames } from "./conversation.js";
import { toLocalInput, zonedIso } from "./zoned.js";

const weekday = (date, timeZone) => date.toLocaleDateString("en-US", { weekday: "long", timeZone });

// The next seven days, as local dates, starting tomorrow.
function nextDays(timeZone, now) {
  const today = toLocalInput(now.toISOString(), timeZone).slice(0, 10);
  return Array.from({ length: 7 }, (_, i) => {
    const day = new Date(`${today}T12:00:00Z`);
    day.setUTCDate(day.getUTCDate() + i + 1);
    return day.toISOString().slice(0, 10);
  });
}

// Evening starts (6 PM) in the next week with nothing on the calendar from 6 to 9 PM.
export function freeEvenings(events, timeZone, now = new Date()) {
  return nextDays(timeZone, now).map((date) => [new Date(zonedIso(`${date}T18:00`, timeZone)), new Date(zonedIso(`${date}T21:00`, timeZone))])
    .filter(([start, end]) => !events.some((e) => new Date(e.start) < end && new Date(e.end) > start))
    .map(([start]) => start);
}

// The owner's friends, the ones they share the most groups with first.
export function frequentFriends(groups, friends, ownerId) {
  const counts = new Map();
  for (const group of groups) for (const m of group.members) {
    if (m.owner_id !== ownerId) counts.set(m.owner_id, (counts.get(m.owner_id) ?? 0) + 1);
  }
  return [...friends].sort((a, b) => (counts.get(b.id) ?? 0) - (counts.get(a.id) ?? 0));
}

export function homeSuggestions({ groups = [], users = [], events = [], me, now = new Date() }) {
  const people = frequentFriends(groups, users, me.id).slice(0, 2).map((friend) => friend.name);
  const along = people.length ? ` with ${joinNames(people)}` : "";
  const items = [];
  // `events` is null when this app has no calendar for the owner, so no evening can be called open.
  const evening = events && freeEvenings(events, me.timezone, now)[0];
  if (evening) {
    const day = weekday(evening, me.timezone);
    items.push({ key: "evening", lead: `${day} evening is open`, title: people.length ? `Dinner${along}` : "Plan a dinner", message: `Dinner${along} on ${day} evening` });
  }
  const last = [...groups].filter((g) => g.state === "Agreed").sort((a, b) => new Date(b.updated_at) - new Date(a.updated_at))[0];
  if (last) {
    const names = last.members.filter((m) => m.owner_id !== me.id).map((m) => m.name);
    items.push({ key: "again", lead: `Last time: ${last.title}`, title: `Do it again${names.length ? ` with ${joinNames(names)}` : ""}`,
      message: `${last.title} again${names.length ? ` with ${joinNames(names)}` : ""}` });
  }
  const saturday = nextDays(me.timezone, now).find((date) => new Date(`${date}T12:00:00Z`).getUTCDay() === 6);
  if (saturday) items.push({ key: "weekend", lead: "This weekend", title: "Something fun on Saturday", message: `Something fun${along} this Saturday` });
  if (people.length > 1 && items.length < 3) {
    items.push({ key: "people", lead: `${joinNames(people)} are on wingman.ai`, title: "Get everyone together", message: `Get together${along} next week` });
  }
  return items.slice(0, 3);
}

export function chatSuggestions({ events = [], me, now = new Date() }) {
  const evening = freeEvenings(events, me.timezone, now)[0];
  return [
    "What's on my calendar this week?",
    evening ? `Am I free ${weekday(evening, me.timezone)} evening?` : "When am I free next week?",
    "Which of my groups need me?",
  ];
}
