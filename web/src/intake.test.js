import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { choiceText, inclusiveDate, requestBody, requestMissing } from "./intake.js";
import { formatMoney, formatValue, groupStatus } from "./format.js";

const trip = JSON.parse(readFileSync(new URL("../../domains/weekend-trip.json", import.meta.url), "utf8"));
const study = JSON.parse(readFileSync(new URL("../../domains/study-session.json", import.meta.url), "utf8"));
const users = [{ id: "bob", name: "Bob" }];
const form = { domain: "weekend-trip", title: " Ski trip ", invitees: ["bob"], details: "Skiing", date_only: ["earliest", "latest"],
  values: { destinations: [{ value: "Winter Park", price: "" }, { value: "Whistler", price: null }],
    earliest: "2026-11-27T00:00:00-08:00", latest: "2026-11-30T00:00:00-08:00", night_count: 1,
    budget_cap_usd: 4000, travel_modes: ["drive"] } };

test("a reviewed request preserves unknown prices and per-person cap, without serializing UI metadata", () => {
  const body = requestBody(form, trip);
  assert.equal(requestMissing(trip, form, users), false);
  assert.deepEqual(body.values.destinations, [{ value: "Winter Park", price: null }, { value: "Whistler", price: null }]);
  assert.equal(body.values.budget_cap_usd, 4000);
  assert.equal(body.values.night_count, 1);
  assert.equal(body.title, "Ski trip");
  assert.ok(!("date_only" in body));
  assert.equal(requestMissing(trip, { ...form, invitees: [] }, users), true);
  assert.equal(requestMissing(trip, { ...form, values: { ...form.values, night_count: undefined } }, users), true);
});

test("unknown fixed monetary fields stay null while real zero prices remain zero", () => {
  const request = { domain: study.id, title: "Review", invitees: ["bob"], values: { topic: "Stats", earliest: form.values.earliest,
    latest: form.values.latest, duration_minutes: 90 } };
  assert.equal(requestMissing(study, request, users), false);
  assert.equal(requestBody(request, study).values.fee_per_person_usd, null);
  assert.equal(requestBody({ ...form, values: { ...form.values, destinations: [{ value: "Local", price: 0 }] } }, trip).values.destinations[0].price, 0);
  assert.equal(formatMoney(null), "Unknown");
  assert.equal(formatMoney(0), "$0");
  assert.equal(formatValue({ type: "number", unit: "usd" }, null), "Unknown");
  assert.equal(choiceText({ value: "Whistler", price: null }, formatMoney), "Whistler · Cost unknown");
  assert.equal(groupStatus({ state: "Blocked", blocker_kind: "information" }).text, "Needs details");
});

test("date-only bounds display inclusive owner-local dates, not exclusive midnight as a chosen return", () => {
  assert.equal(inclusiveDate(form.values.earliest, "America/Los_Angeles"), "2026-11-27");
  assert.equal(inclusiveDate(form.values.latest, "America/Los_Angeles", true), "2026-11-29");
});
