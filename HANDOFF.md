# Handoff

`AGENTS.md`, the [brief](docs/Agent_Coordination_Project_Brief.md), [technical spec](docs/Agent_Coordination_Technical_Spec.md), and [assignment](docs/assignment/Assignment_4_Description.md) govern this repository. Address the owner as rwade; use short direct bullets.

## Working rules

- Use native Codex GPT-6.1 Sol High subagents when delegation is requested. No external development-agent processes. Do not use the design-taste-frontend skill.
- Preserve real A2A, owner-local private context, code-enforced disclosure and probing limits, exact-term human approvals, and configuration-only domain differences.
- Work in the current checkout. New branches, pushes and PR creation require the owner's instruction; this planning branch and PR are explicitly authorized. Do not merge without being asked.
- Start services hidden and browsers headless. Never touch port 8000. Never reset owner data or seed groups. Owner acceptance is a real browser demo, separate from simulated verification.
- Reviews and new evaluation cases follow AGENTS.md isolation rules. Do not edit PROCESS_LOG.md or the launch-video brief.

## Current requested work

- The owner requests a research-backed, decision-complete planning-with-self-correction specification, exactly one next-up milestone linking to it, and a concise PR with 2-6 paragraphs covering behavior, implementation approach, grading and product value. No feature code is requested in this task.
- Native planning_spec_author researches current primary literature, then assignment requirements, then existing implementation, and authors docs/Planning_Self_Correction_Spec.md plus the technical-spec cross-reference/milestone. Root personally reviews the work and owns README, this handoff, Git and PR creation.
- The owner explicitly emphasizes the Evaluation and Results criterion: the feature's measurable evidence also feeds the broader capstone evaluation. Follow the specification for decisions, evaluation protocol and scope.
- The researched specification and root review are complete. Root checks source citations, executable strategy changes, atomic verification, privacy, budgets and evaluation comparability; documentation validation precedes the planning commit and PR. Implementation and evaluation execution are not started.

## Git state

- Main and origin/main include `23e9c48`; the owner explicitly authorizes pushing the five preceding local commits to main, and that push is complete.
- Current branch: docs/planning-self-correction-spec, created from updated main. The planning PR targets main and contains documentation only.
- Do not merge this PR or start implementation without a new owner request.

## Application baseline

- The connected owner-app implementation is in `621f519`. Its scope and capability mapping live in README and the technical spec. M5 owner browser acceptance remains pending.
- Recorded code verification: 182 coordinator/representative tests with zero skipped, 8 ADK plug-in tests, 23 web tests and production build pass. These are the baseline's recorded results, not fresh checks for this documentation-only task.
- Independent design review precedes the final fresh simulated-user review. The simulated dinner reaches Agreed through explicit approvals and opens its linked Calendar event. Relative-date and named-note defects pass focused browser rechecks. Reports remain in scratch/connected-ux/post-design-mock/; initial failures are retained.
- Actual Nextcloud writes and restart persistence are inspected in scratch/connected-ux/real-nextcloud-commitments.json and persistence-after.json. Subjective note/text-rule interpretation remains model-evaluated. Automatic learning is deferred.

## Runtime

- This planning task does not start, stop, reset or deploy application services. Recheck live status before a browser demo; runtime observations in earlier artifacts are not a fresh health check.
- Main addresses: coordinator 127.0.0.1:8010; Firestore emulator 127.0.0.1:8085; Nextcloud 127.0.0.1:8080. Apps: http://alice.localhost:9201, http://bob.localhost:9202, http://carol.localhost:9203, http://dave.localhost:9204; simulated passwords are lowercase first names. A2A ports 9101-9104.
- Coordinator startup explicitly needs FIRESTORE_EMULATOR_HOST=127.0.0.1:8085 and GCP_PROJECT_ID=demo-capstone; .env alone does not select the emulator. Stopping the in-memory emulator erases coordinator state.
- Last inspected main groups: dinner-69b7d0b2 Blocked v2 and dinner-405309c7 AwaitingOwners v2. Preserve owner records and decisions.
- Isolated review stacks on 8025/9321-9324/9221-9224 and 8045/9341-9344/9241-9244 are stopped; their data remains intact. Port 9521 and the isolated 9152 service are stopped. Cloud deployment is unverified.

## Next work

- The next implementation milestone is M5a in technical spec section 17, linked to the planning-with-self-correction specification. Its proposed behavior and acceptance gates remain unimplemented until separately authorized.
- M6 broader evaluation, complete real injection-trace deliverables, M7 submission, cloud deployment and owner acceptance remain separate work. Feature-level evaluation does not complete those milestones automatically.
