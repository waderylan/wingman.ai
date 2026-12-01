import assert from "node:assert/strict";
import test from "node:test";
import { currentStep, missingLine, outcomeText, repeatNote, repeatText, sharingLine } from "./setup.js";

const steps = [{ id: "routine", answer: "x" }, { id: "must_haves", answer: null, skipped: true }, { id: "preferences", answer: null }];

test("setup reopens at the address's step or the first unanswered question", () => {
  assert.equal(currentStep("review", steps), "review");
  assert.equal(currentStep(null, steps), "preferences");
  assert.equal(currentStep(null, steps.slice(0, 2)), "sharing");
});

test("the home card names exactly what is missing", () => {
  assert.equal(missingLine(["friends"]), "Add your friends");
  assert.equal(missingLine(["routine", "rules", "friends"]), "Add your weekly routine, rules and friends");
});

test("a repeating event reads as days and times", () => {
  assert.equal(repeatText({ days: ["TU", "TH"], start_time: "18:00", end_time: "20:30", until: null }), "Tue, Thu, 6:00 PM to 8:30 PM");
  assert.equal(repeatText({ days: ["MO", "TU", "WE", "TH", "FR", "SA", "SU"], start_time: "00:05", end_time: "12:00", until: "2030-03-01" }),
    "Every day, 12:05 AM to 12:00 PM, until 2030-03-01");
});

test("a repeat reads as the days it falls on", () => {
  assert.equal(repeatNote({ days: ["WE"], until: null }), "Repeats on Wed");
  assert.equal(repeatNote({ days: ["MO", "TU", "WE", "TH", "FR", "SA", "SU"], until: "2030-03-01" }), "Repeats every day, until 2030-03-01");
});

test("each preview outcome says why in the person's terms", () => {
  const fields = [{ name: "cost_per_person_usd", label: "Cost per person", type: "number", unit: "usd" }];
  assert.equal(outcomeText({ works: true }, fields), "Works for you");
  assert.equal(outcomeText({ works: false, event: "Climbing" }, fields), "Doesn't work: you have Climbing then");
  assert.equal(outcomeText({ works: false, rule: { field: "cost_per_person_usd", op: "<=", value: 50, text: "x" } }, fields),
    "Doesn't work: Cost per person ≤ $50");
});

test("the sharing summary lists only what new groups see", () => {
  assert.equal(sharingLine({ reasons: false, availability: false }), "New groups see whether a plan works.");
  assert.equal(sharingLine({ reasons: true, availability: true }), "New groups see whether a plan works, your reasons and your busy times.");
});
