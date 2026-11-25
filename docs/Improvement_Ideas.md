# Potential improvements

These ideas are deferred. Current behavior and requirements live in the [technical spec](Agent_Coordination_Technical_Spec.md); grading requirements live in the [assignment](assignment/Assignment_4_Description.md).

## Remember useful clarifications

- Offer to save a preference when an owner resolves an unclear part of a plan. State the exact information and whether it applies to this group, this group type, or future decisions.
- Save owner-confirmed context in the owner's private notes. Create or change a structured must-have only through the existing explicit confirmation flow.
- Distinguish a one-time exception from a lasting preference. Approval of one plan does not imply a general preference for its terms.
- Keep the owner's source statement and a reference to the decision privately, so the owner can inspect, correct, or remove what is remembered.
- Use later evaluations to check whether a saved clarification reduces repeated questions. Never infer a new disclosure grant or permission from conversational behavior.

## Keep information useful

- Identify preferences that conflict with a newer owner statement and ask for a targeted correction when necessary.
- Allow owners to see which saved information affected a decision in their private app, while keeping the group's conversation limited to authorized answers.
- Consider dedicated detection of changes made directly in Nextcloud Notes.
- Evaluate whether agreed group plans should count as busy time in later coordination, without duplicating personal events or treating a group's own plan as a new conflict.
- Extend intake checks across terse phrasing, corrections, and ambiguous estimates while preserving unknown facts.

## Measure improvement

- Compare repeated tasks with and without owner-confirmed clarifications: valid agreements, repeated questions, unwanted proposals, corrections, disclosure, latency, and token cost.
- Test that one owner's correction does not change another owner's records or another group's permissions.
- Include contradictory, outdated, and malicious note content. Keep subjective preference interpretation separate from deterministic hard-constraint verification.
- Report controlled simulated-owner results separately from real owner feedback. A smaller number of questions counts as improvement only when decision quality and owner control are preserved.
