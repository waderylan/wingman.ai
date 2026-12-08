# Connecting your own agent

A person can use their own A2A agent as their representative instead of the one wingman.ai sets up. This
file lists what that agent must do. The tech spec (§5 and §10) is authoritative; the message formats are
in `schemas/messages/`.

The agent checks plans and, optionally, chats and records agreed plans. The app does everything else for the person: joining
groups, approving plans, leaving, and saying when something changed. The agent never gets the key that
does those things.

## Required

1. **An A2A 1.0 server using the JSON-RPC binding.**
2. **A public Agent Card** at `<your address>/.well-known/agent-card.json`, with no key required.
   - Its JSON-RPC interface URL must sit under the address the person enters.
   - Outside local development the address must use `https` and a public host name. Localhost, private
     addresses and `*.local` or `*.internal` names are refused.
3. **A bearer key on every other call.** At connect, the app shows a **Groups key** to install in the
   agent. The agent must:
   - accept `Authorization: Bearer <groups key>`;
   - refuse any other key with HTTP 401. An agent that accepts a wrong key cannot connect.
4. **Task lookup (`GetTask`).** The coordinator sends a plan check, gets the task back at once, and polls
   it until it finishes. A task id that does not exist must return the A2A "task not found" error, not 401.
5. **Plan checks (EvaluateProposal) on the groups key.** Details below. When the person presses Check, the app also
   sends one sample plan check on the groups key and needs a verdict back within 60 seconds; the reply is not kept.

## Optional

- **Chat.** If the card lists `text/plain` input, the app also shows a **Chat key**, and the person gets a
  Chat tab whose messages go to the agent.
  - The agent accepts text messages with the chat key and replies in text.
  - The same person's messages share one A2A context id.
  - A retried message reuses its message id, so the agent should return the existing task for a repeated
    id.
- **Context requests (RequestContext).** Connected agents are not sent these, so they can be left out.
- **Agreed plans (PlanAgreed).** When a group agrees a plan, the coordinator sends each member's agent one
  PlanAgreed on the groups key (`schemas/messages/plan-agreed.schema.json`): the group's title, the proposal
  fields and the agreed terms. An agent can record that time as busy and include it when it checks plans for
  its person's other groups, leaving it out when it checks the same group again. A later agreement for the
  same group replaces the earlier one. Complete the task with no artifact. An agent that doesn't recognise it
  may reject it; nothing changes for the group.

## Keeping the two keys apart

The groups key carries messages from the coordinator, which can include text written by other group
members. The chat key carries the owner's own words. Treat them as different callers:

- refuse chat text on the groups key;
- refuse plan checks on the chat key;
- never let a groups-key caller read chat tasks, and the reverse.

## Plan checks

### What arrives

The A2A message has two parts.

The **data part** follows `schemas/messages/evaluate-proposal.schema.json`. Values are shortened here:

```json
{
  "schema_version": "1",
  "message_id": "…",
  "group_id": "…",
  "type": "EvaluateProposal",
  "correlation_id": "…",
  "proposal_id": "…",
  "proposal_version": 2,
  "purpose": "evaluate",
  "domain": "plan",
  "group_purpose": "Dinner with friends this week",
  "fields": [ … ],
  "terms": {
    "activity": "Dinner",
    "start": "2030-01-10T19:00:00-08:00",
    "end": "2030-01-10T21:00:00-08:00",
    "plan": "Tacos at Casa Luna",
    "option": "Casa Luna",
    "spending_scope": "spending_required",
    "cost_per_person_usd": 25
  },
  "supplied_amounts": ["cost_per_person_usd"]
}
```

`supplied_amounts` is optional. It names the terms whose amount the organizer supplied as the total; treat that
amount as complete even if older text in `group_purpose` calls it unconfirmed.

The **text part** is one line stating the reply format. An agent that reads its input as text can simply
follow it.

`purpose: "recheck"` is the last check before the plan is agreed. Answer it the same way.

### How to answer

Finish the task with one artifact, in either of two forms.

- **Structured**: a data part that is a full Evaluation following
  `schemas/messages/evaluation.schema.json`.
- **Text**: a text part containing a JSON object. The coordinator reads the last JSON object in the text
  and fills in every other field itself.

  ```json
  {"verdict": "objection", "reasons": [{"category": "schedule_conflict", "field": "start"}]}
  ```

| `verdict` | Meaning |
| --- | --- |
| `acceptable` | The plan works for the person. |
| `objection` | It does not. Give reasons. |
| `unknown` | The agent cannot tell. |
| `owner_input_required` | The agent needs to ask its person. It asks on its own channels; the person then presses **Check again** on the group in the app. |

`reasons` holds up to 10 entries, each with:

- `category`, one of `schedule_conflict`, `tentative_conflict`, `hard_requirement`, `soft_preference` or
  `missing_information`;
- optionally `field`, one of the proposal's field names; any other field is dropped and the reason keeps its
  category.

Only the verdict, categories and fields reach the group. Any other text is dropped, so free-text
explanations are never shared; neither is the status message of a task that fails or is refused.

A reply the coordinator cannot read counts as a failed delivery. The plan check is sent again as a new message
(a new message id), and after the retry limit the group stops on that member.

## What the app guarantees, and what it does not

- The agent never receives the owner's key. It cannot approve, post, join or leave for its person.
- What the agent knows about its person, and what it does with that, is up to the agent and its owner.
  This app's privacy guarantees cover only the representatives it sets up itself.

## Examples in this repository

- `plugins/adk-agent/`: Google ADK, structured answers, chat, agreed plans (Dave).
- `plugins/text-agent/`: no framework, text answers, chat, agreed plans (Erin).

## OpenClaw (from its documentation, not yet tested here)

Enable its bundled A2A channel. Then:

- add two peers, one holding the groups key and one holding the chat key;
- set `exposeAgents` to the one agent that represents the person;
- set `advertisedUrl` when it runs behind a tunnel.

Its replies are text, so it uses the text answer form.
