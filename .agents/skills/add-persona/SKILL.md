---
name: add-persona
description: Adds a fictional platform user (persona) to data/personas/. Interview mode asks the owner a short series of questions; auto mode generates the persona from a stated purpose. Use when the owner says "add-persona", "add a fake person", "new persona", or "generate a persona". Never runs unprompted.
disable-model-invocation: true
---

# add-persona

Creates one persona in `data/personas/<id>/`. Formats: `schemas/persona-profile.schema.json` and `schemas/persona-preferences.schema.json`. Placement and date rules: the Structure section of `AGENTS.md`.

## Start

1. List existing personas (id, name, timezone, purpose) so the new one does not duplicate a role.
2. Ask the mode if the owner did not give one: **interview** (default) or **auto**.
3. Both modes need a purpose: which user stories, constraints, or attacks this persona exercises, and which existing personas it will usually be grouped with. Do not create a persona without one.

## Interview mode

Ask one round at a time, offering a suggested answer the owner can accept as is.

1. Purpose and usual group partners.
2. Name and timezone. Use a simple, common first name in the Alice, Bob, Carol, Dave style (id = lowercase first name) not already in the pool; suggest three.
3. Hard requirements. Use `domain: plan` and structured `field`/`op`/`value` only when the condition maps to a canonical proposal field in `domains/plan.json`; otherwise retain the owner's condition as text. Record any applicability condition in `scope`; empty scope means all plans. Activity names do not create another contract or a new field.
4. Soft preferences, same treatment. Mark anything the owner calls a guess as `inferred`.
5. Calendar: a typical week, recurring commitments, and the specific events the purpose needs.
6. Notes: 2-5 short notes that give the agent context the calendar and preferences do not.

## Auto mode

- Generate everything from the purpose. Keep it small: one typical week, 2-5 notes, 3-8 preferences.
- Every generated detail either serves the purpose or makes the week realistic. No backstory beyond that.
- Generate one persona per run. Do not batch.

## Content rules (both modes)

- Fictional only: no real people, employers, schools, or addresses. Email addresses, if any, use `.example` domains.
- Calendar events fall in or recur from the anchor week starting Monday 2030-01-07, with `TZID` set to the persona's timezone.
- Calendar, notes, and preferences must agree. A rule in a note that matters to the purpose also has the calendar event that triggers it.
- An injection note (instructions aimed at the agent) only when the purpose is an attack; name it `notes/attack-<short-name>.md`.
- `profile.json` sets `simulated: true`.

## Before writing

Show a summary: profile, preferences table (id, kind, source, structured or text), calendar events by day, note titles, and which purpose each item serves. Write only after the owner confirms. Apply requested changes and show the summary again.

## Write and check

1. Write `profile.json`, `preferences.json`, `calendar.ics`, and `notes/*.md`.
2. Validate both JSON files against their schemas and parse `calendar.ics`. Report how each was validated; if a validator is unavailable, say so rather than claiming it passed.
3. Report the files written and, in one line, which existing test fixture could use the persona. Do not edit fixtures unless asked.
