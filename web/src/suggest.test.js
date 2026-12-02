import assert from "node:assert/strict";
import test from "node:test";
import { freeEvenings, frequentFriends, homeSuggestions } from "./suggest.js";

const me = { id: "alice", timezone: "America/Los_Angeles" };
const now = new Date("2030-01-07T20:00:00Z"); // Monday noon in Los Angeles

test("free evenings skip days with something between 6 and 9 PM local time", () => {
  const busy = [{ start: "2030-01-08T19:00:00-08:00", end: "2030-01-08T20:00:00-08:00" }];
  const days = freeEvenings(busy, me.timezone, now).map((d) => d.toISOString());
  assert.equal(days[0], "2030-01-10T02:00:00.000Z"); // Wednesday 6 PM local; Tuesday is taken
  assert.equal(days.length, 6);
});

const friends = [{ id: "dave", name: "Dave" }, { id: "carol", name: "Carol" }, { id: "bob", name: "Bob" }];
const groups = [
  { title: "Dinner", state: "Agreed", updated_at: "2030-01-01", members: [{ owner_id: "alice", name: "Alice" }, { owner_id: "bob", name: "Bob" }] },
  { title: "Hike", state: "Closed", updated_at: "2029-12-01", members: [{ owner_id: "alice", name: "Alice" }, { owner_id: "bob", name: "Bob" }, { owner_id: "carol", name: "Carol" }] },
];

test("friends the owner shares the most groups with come first, and only friends are listed", () => {
  const people = [{ id: "erin", name: "Erin" }, ...friends];
  assert.deepEqual(frequentFriends(groups, people, "alice").map((f) => f.id), ["bob", "carol", "erin", "dave"]);
});

test("home suggestions name the friends the owner plans with most", () => {
  const items = homeSuggestions({ groups, users: friends, events: [], me, now });
  assert.equal(items[0].message, "Dinner with Bob and Carol on Tuesday evening");
  assert.equal(items[1].message, "Dinner again with Bob");
});

test("without a calendar no evening is called open", () => {
  const items = homeSuggestions({ groups, users: friends, events: null, me, now });
  assert.ok(items.every((item) => item.key !== "evening"));
});
