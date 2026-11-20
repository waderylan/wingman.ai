# AGENTS.md

CSCI 599 Capstone (Assignment 4): a system where people's personal AI agents coordinate toward a shared group decision, each within its owner's permissions.

## Sources of truth

- `Agent_Coordination_Project_Brief.md`: what the product is, why, user stories, and excluded scope.
- `TECH_SPEC.md`: how it is built. Components, A2A messages, data model, persistence, permission enforcement, approval flow, restart behavior, and the decided/open lists.
- `Assignment_4_Description.md`: grading requirements. It is authoritative over both.
- Read all three before working. Point to them; do not restate them elsewhere.
- If code and a spec disagree, report it in one line. Do not silently change either.
- Guardrails must be enforced in code or architecture, never only in prompts. If A2A is claimed, the A2A wire protocol must actually be in use.

## Scope

- Build only what was asked. Do not add features, reviewers, UI changes, evals, tests, or dependencies beyond the request.
- Do not pitch features. At most one line at the end of a report naming an idea; never implement it unprompted.
- Do not start the next task without being asked.
- Anything excluded or deferred in the brief stays out.

## Vocabulary and reporting

- Use only the terms defined in the brief and tech spec. Do not invent labels, IDs, tags, or process words.
- End each task with a plain-language report: what changed, the command or screen that shows it, and what is not done. No shorthand notation.
- Give times in Los Angeles time. State exactly what is running and what is not.

## Truthfulness

- Claim only what was run and inspected. A successful response or status code is not proof the result is correct; check the actual output.
- Look up current documentation for SDKs, protocols, and APIs (A2A version, framework interfaces) instead of relying on memory.
- Verify against real running agents, the real store, and real restarts. Fixtures are for repeatable unit checks only.
- Label simulated humans and simulated data as simulated. Never present them as real user validation.

## Code

- Smallest clean design that works, readable by an intern. No dead code, speculative abstraction, unused options, or comments that restate the code.
- Fix root causes in shared code. Never hardcode behavior to make a specific test or example pass.
- Write a test only for behavior that could break and matters. Never add tests to raise the passing count.

## Docs

- Allowed docs: the brief, `TECH_SPEC.md`, `README.md`, the evaluation report, and `PROCESS_LOG.md`. Do not create other Markdown files, progress logs, handoff notes, or work trackers.
- Write in the present tense about the current state. No references to earlier versions or history.
- Each fact lives in one file. No filler, importance claims, or rationale unless a decision cannot be understood without it.
- When a feature, guardrail, eval, or deployment detail changes, update its row in the README Capability-to-Code Map in the same commit.
- `PROCESS_LOG.md` belongs to Rylan Wade. Do not edit it.

## Git and safety

- Work in the current checkout and branch. Do not create branches or worktrees unless asked.
- Commit after each substantial, working block of work, not after every small change. Push or merge only when asked.
- Commit messages: a concise subject, then a body of 1-4 `-` bullets summarizing the changes.
- Never delete files, branches, or data without first listing what will be removed and getting approval.
- Secrets live only in `.env` (git-ignored). Never print, log, or commit them; `.env.example` holds placeholders only.

## Deciding vs. asking

- Implementation details: decide, and state the choice in one line in the report.
- Product behavior, permissions, privacy, scope, or anything on the tech spec's open list: stop and ask one short question.
- If the same approach fails twice, stop and explain what was tried and what is blocking.

## Testing and review

- Reviews, simulated users, and new evaluation cases come from an isolated subagent given only the brief and tech spec, not the implementation or prior results.
- Prompt-injection tests run against the system's real attack surfaces and save their execution traces.
