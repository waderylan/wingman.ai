# Connected representatives: plan

Draft, 2026-12-01. Branch `connected-agents` from origin/main `09aa8ad`. This plan stays in `docs/` until
the milestone is implemented. It then moves to `archive/`, which Git ignores.

## Goal

A person signing up picks one of two equal paths:

- **Set one up here**: today's hosted representative (routine, must-haves, preferences, notes).
- **Connect my own**: any A2A agent the person runs (OpenClaw, Google ADK, anything that meets the
  participant contract), reached by its URL.

Both paths end on the same account: sign-in, Home, New group, groups, Friends, approvals and Chat in this
app. Friends see no difference in a group.

A connected person can later reconnect at a new address, or switch to one set up here. A hosted person
cannot switch to a connected one.

## What the person sees

### Sign-up

1. **Create an account**: name, username, password, unchanged.
2. **Your representative**: two choices, nothing else on the screen.
   - `Set one up here`
   - `Connect my own`

### Set one up here

Unchanged: routine, must-haves, preferences, notes, sharing, friends, review, You're set up.

### Connect my own

1. **Its address**: one field, `https://…`, Continue. The app reads the Agent Card and shows its name.
2. **Keys**: two keys, each with a Copy button: `Groups key` and `Chat key`. Then a `Check` button.
3. **Check** runs, with the working spinner and step labels from code. It ends in either `Connected` or a
   one-line reason, such as `It accepted a wrong key` or `No answer at that address`.
4. **Add friends**: the same step as the other path.
5. **You're set up**: the same step as the other path.

The account is created only when Check passes. Leaving earlier creates nothing.

### After setup

| | Set up here | Connected |
| --- | --- | --- |
| Top navigation | Home, Calendar, Notes, Chat, Friends, Rules | Home, Chat, Friends |
| Home | Unchanged | Unchanged, except no `Check my plans` and no setup card |
| New group (chat or form) | Unchanged | Unchanged. It runs on this app's setup model, as today, and needs no personal records. |
| Group page | Unchanged | No Sharing menu item, no Calendar link. Everything else is identical. |
| Chat | Unchanged | Messages go to the person's agent. Replies show as plain bubbles: no result rows, no web search button, no quick questions, no Open links. Group links stay. |
| Approvals | In this app | In this app |

A connected member appears in groups as `Dave's representative`, exactly like a hosted one.

When a connected agent answers that it needs its person, that person sees a `Check again` button on the
group page. Everyone else sees `Waiting on Dave`.

### Reconnect and switch

Clicking the avatar in the top bar opens a menu. For a connected person it holds two items:

- **`Reconnect`**: the Connect steps again (address, new keys, Check). The old keys stop working once Check
  passes.
- **`Set one up here`**: a dialog with a single `Switch` button. After the switch, setup opens at the
  routine step.

After either one, every group still planning checks its current plan again, the same as after a calendar
change. Agreed plans stay agreed. A hosted person's menu has no switch.

### Copy

Short and plain, no hints. The only new words are the ones listed above: `Your representative`,
`Set one up here`, `Connect my own`, `Groups key`, `Chat key`, `Check`, `Connected`, `Check again`,
`Reconnect`, `Switch` and the one-line reasons. No privacy explanation appears on screen; the tech spec
states the limit.

## How it works

### Accounts and runtimes

- **Account store**: the account row gains `representative`, either `hosted` or `connected`.
- **`/api/me`**: returns `representative: { kind, name, chat }`. The web app picks tabs and screens from it.
- **Runtime split**: `open_runtime` becomes one account part used by both paths, plus one of two
  representative parts.
  - **Account part**: me, progress, users, friends, home, groups, decisions (the approval graph), group
    messages, New group intake, and the inspector routes.
  - **Hosted part**: today's calendar, notes, rules, setup, private chat, coordination worker, A2A app,
    commitments and change notices.
  - **Connected part**: the chat relay and joining groups. It has no personal records and no A2A server.
- **Routes**: a route without a part answers 404.
- **Scheduler**: unchanged. Connected runtimes run only `join_invitations`.

### Connect, check and enroll

1. **Address check**: the URL is checked with the coordinator's rules (`agent_url_error`, moved to a shared
   module so the service can check before enrolling). The Agent Card is fetched. Its JSON-RPC interface
   must sit under the given address, the same rule the coordinator pins to.
2. **Keys**: the service creates the owner token, the groups key (the coordinator token) and the chat key.
   They are held for this sign-up only until Check passes.
3. **Check**: three `GetTask` calls for a task id that does not exist. None of them reaches the agent's
   model.
   - A random wrong key must be refused.
   - The groups key must be accepted, which shows up as "task not found" rather than "unauthorized".
   - The chat key must be accepted in the same way, but only when the card lists text input.

   Together these show the person controls the agent: it enforces keys, and the keys we issued are
   installed. An agent that accepts any key is refused.
4. **Provisioning**: provisioning a connected account creates the state directory (credentials, profile,
   chat transcript, approvals, intake), enrolls with the coordinator using the agent's URL, and writes the
   account row last. It creates no Nextcloud user. Failure undoes everything, as today.

### Joining groups

- The connected part joins invitations with the owner token, which never leaves this service.
- The person's agent never holds the owner token, so it cannot approve, leave or post as the person.
- It joins with `verdict` and `reason_categories`. It adds `availability` only if the agent answered a
  context request during Check. No current agent does, so the planner asks connected members for nothing.
- Leaving works exactly as it does for hosted members.

### Plan checks from agents that answer in text

- **Envelope**: `EvaluateProposal` gains one short text part that states the reply format: a JSON object
  with `verdict` and `reasons`. Hosted representatives and Dave ignore it.
- **Reading replies**: `answer_from` (`coordinator/app/a2a_client.py`) also reads a text artifact. It takes
  the last JSON object in the text, up to a size limit.
  - When the object has no envelope, the coordinator fills it from its own request: ids, version and
    revisions.
  - It keeps only `verdict` and `reasons`. Each reason keeps only `category` and `field`, which are checked
    against the schema enums and the proposal's fields.
- **Unreadable answers**: an unreadable answer is a failed delivery, not a permanent one, so the normal
  retries apply. After that the group stops on the existing message, "`Dave's representative` didn't
  answer".
- **No special cases**: the coordinator still has no branch on agent kind. Any agent may answer either way.

### Chat relay

- **Sending**: each Chat message is sent to the agent as an A2A text message with the chat key.
  - The message id is the browser's operation id, so a retry returns the same task.
  - The context id is one per owner.
  - The message is sent with `returnImmediately`, then polled with `GetTask`.
- **Step labels**: `Sending`, then `Waiting for <agent name>`. After 120 seconds the chat shows
  `No reply yet` with Retry, which re-sends the same message id.
- **Storage**: the transcript is kept in `relay_transcript.jsonl` in the owner's state directory, in the
  existing chat format, so `Chat.jsx` renders it with the same components.
- **Keys stay separate**: the coordinator never sees these messages. An agent can tell its owner from the
  coordinator by which key arrived, as the spec requires (separate owner and coordination paths).

### "Ask my person" from a connected agent

- The agent replies `owner_input_required`. The group shows `Waiting on Dave`, the same as for a hosted
  member.
- The agent asks its person on its own channel; this app never sees the question.
- After answering there, the person presses `Check again` on the group page in this app.
- The service then sends the existing owner-API context-changed notice for that group, with the owner
  token. The coordinator asks the agent to check the plan again.
- Agents get no new way to call the coordinator.
- The final freshness check before Agreed already re-checks every member, so a stale answer cannot become
  agreement.

### Reconnect and switch, underneath

- **New coordinator endpoint**: `PUT /api/enrollments/<owner id>/agent` takes a new `a2a_url` and a new
  coordinator token. It needs the enrollment credential and runs the same URL checks. This is the
  "authenticated re-enrollment" the spec requires for endpoint changes.
- **Reconnect**: after Check passes, the service calls that endpoint and saves the new keys. Dispatches
  already waiting reach the new address, because the coordinator reads the agent record on every call.
- **Switch to hosted**: the service creates what a hosted sign-up creates and the account lacks (Nextcloud
  user, hosted state files). It then:
  1. points the agent record at `/a2a/<owner id>` through the same endpoint;
  2. sets the account row to `hosted`;
  3. replaces the connected runtime with a hosted one;
  4. deletes the old chat key.

  A failure undoes the new parts and leaves the account connected.
- **Re-checks**: after either one, the service sends a context-changed notice for every group still
  planning. Approvals of the current plan follow the existing stale-approval rules.
- **Chat history**: the relayed transcript is kept in its own file (`relay_transcript.jsonl`). After a
  switch, hosted Chat starts empty.

### Under the hood (inspector, when on)

- **Chat turns**: each relayed turn gets a row `Sent to <agent name>` with seconds and the task state.
  The fold shows the raw A2A request and reply, the same fold as group A2A messages. There are no model
  rows, because the agent's models are not visible to this app.
- **Groups**: coordinator calls are unchanged. A text Evaluation shows its raw text and the parsed result.
  A rejected one appears as `Answer rejected` with its reason, the same row the planner rejections use.
- **New group intake**: unchanged. It runs on this app's model, so its model and search rows still appear.
- **Check during connect**: no inspector. It shows `Connected` or the one-line reason.

## Dave becomes the reference connected account

- **Seeding**: seed connects Dave through the same provisioning as a connected sign-up, using his plug-in's
  URL and keys. His password stays `dave` and he signs in at the main app.
- **Plug-in changes**:
  - Accept the groups key for `EvaluateProposal` and the chat key for text chat. An ADK chat agent answers
    chat.
  - Each key is refused on the other's work.
- **Removed (approved 2026-12-01)**:
  - `plugins/adk-agent/owner_app.py` and `owner.html`
  - `web/src/participant.jsx`
  - the plug-in's join loop and calendar sync that use the owner token
  - their tests
  - the `dave.localhost:9204` page in `run.ps1` and the README

## Agents used to test it

Each agent covers a different way of answering. All of them run as separate processes and talk only over
A2A.

| Agent | Built with | Plan answers | Chat | Used for |
| --- | --- | --- | --- | --- |
| Hosted representatives (Alice, Bob, Carol) | This app (LangGraph) | Structured data | Hosted chat | The other members of mixed groups, and the switch to hosted |
| Dave's plug-in (`plugins/adk-agent/`) | Google ADK | Structured data | New: ADK chat on the chat key | The reference connected account; seeded through the connect path |
| A text-only plug-in (new, `plugins/text-agent/`) for a new persona, Erin | `a2a-sdk` plus one model call through an OpenAI-compatible endpoint; no agent framework, no new dependency | JSON in a text reply | Plain text replies | The text-answer path and a chat relay with no structured parts, the way most outside agents answer |

- **Erin**: the text-only plug-in is the stand-in for OpenClaw-style agents. Like Dave's plug-in, it uses
  only `schemas/` and the A2A protocol. Erin is written directly against the persona schemas, with a plug-in
  config like Dave's.
- **OpenClaw**: optional and later. If it is run, it connects exactly like Erin, with two peers holding the
  groups key and chat key and `exposeAgents` limited to one agent. Facts from that run go into
  `docs/research/openclaw.md`. Until then, the plan's OpenClaw claims come from its docs only.

## Safety and evaluation

| Boundary | Enforced in |
| --- | --- |
| The agent never holds the owner token, so it cannot approve or post as its person | Connected part of the service; coordinator owner API |
| Groups key and chat key are separate; each is refused on the other's work | Check during connect; agent configuration |
| An agent that accepts a wrong key cannot connect | Check during connect |
| Agent URL rules and card endpoint pinning | Shared URL check; `enrolled_endpoint` |
| Only verdict and reason categories enter the coordinator; free text and unknown fields are dropped | `answer_from` text reading; `evaluation.schema.json` |
| Size limits and the existing delivery retry limits | Coordinator A2A client and outbox |

This milestone checks these boundaries with ordinary tests (see Tests worth writing). The privacy claim
stays limited to hosted representatives (spec §10).

Left for the evaluation milestone (M6): prompt-injection cases against connected agents, mixed-group
evaluation runs, and any hostile test agent they need. Per AGENTS.md, an isolated subagent writes those
cases from the brief and spec alone.

## Docs to change (same commits as the code)

- **Brief**: the default personal agent section, user stories 2 and 4, and the excluded-scope row for
  third-party agents.
- **Tech spec**:
  - §3 (a connected path added beside sign-up)
  - §4 components (the connected part)
  - §5 (connect, keys, check, enrollment; the third-party challenge becomes implemented)
  - §6 account row
  - §8 joining
  - §10 (text Evaluations, chat relay)
  - §17 milestone row
- **Other docs**: README Capability-to-Code Map, `docs/Deployment_Topology.md`, `docs/EVALUATION.md`,
  `HANDOFF.md`, and the `plugins/` line in AGENTS.md.

## Tests worth writing

- Check refuses an agent that accepts a wrong key, and refuses a card pointing outside its address.
- A connected account has no personal routes. Its owner token is not in anything sent to the agent.
- Text Evaluations: the envelope is filled in, unknown fields and free text are dropped, and an unreadable
  answer retries and then stops.
- The chat relay retries with the same message id, and the groups key cannot chat.
- Switch to hosted:
  - a failure part-way leaves the account connected;
  - success points the coordinator at `/a2a/<owner id>` and re-checks groups still planning;
  - a hosted account has no switch route.

## Build order

1. Answer the open questions; update the brief and spec.
2. Coordinator: text Evaluations, the reply-format text part, and the agent endpoint update.
3. Service: account kind, runtime split, connect check, connected provisioning, joining, chat relay,
   `Check again`, reconnect, switch to hosted, inspector rows.
4. Web: sign-up choice, Connect steps, tabs by kind, Chat for connected accounts, group page items, avatar
   menu.
5. Dave: connect through seeding, two keys, ADK chat, removals.
6. Erin and the text-only plug-in.
7. Owner demo.

### Milestone

This is its own milestone, **Connected representatives**, placed after Accounts and setup and before Cloud
deployment. Its row in tech spec §17:

| Milestone | Completion evidence | Demo the owner runs |
| --- | --- | --- |
| Connected representatives | Sign-up offers both paths. A connected account passes Check, joins groups, chats and approves in this app. Its agent never holds the owner token. Text and structured plan answers both work. Reconnect and the switch to hosted re-check planning groups. Dave and Erin are connected accounts. | The owner demo below |

## Owner demo

With only accounts seeded:

1. Sign up a new account with `Connect my own`, pointed at a second copy of the text-only plug-in. Copy
   the keys, run Check, add Alice.
2. Sign in as Dave and see the same app, with Chat going to his ADK agent.
3. As Alice, plan with Bob (hosted), Dave, Erin and the new account. Every connected member checks the plan
   over A2A, and everyone approves in this app.
4. Turn the inspector on. Raw A2A messages and the text answers appear in the group, and the relayed chat
   turn appears under Chat.
5. Move the new account's plug-in to another port and use `Reconnect`. The group keeps going.
6. As the new account, use `Set one up here`. Setup opens, and the open group checks its plan again with
   the new representative.

## Decisions (owner, 2026-12-01)

- The choice of path has its own second sign-up screen.
- Connected people can reconnect at a new address and can switch to hosted. Hosted people cannot switch to
  connected.
- A switch or reconnect re-checks every group still planning. Agreed plans stay agreed.
- Dave's separate approvals site and the plug-in code that uses his owner token are deleted. Dave uses the
  main app.
- After a connected agent asks its person, the person presses `Check again` in this app.
- This is its own milestone, Connected representatives.
- Testing uses Dave's ADK plug-in and a new text-only plug-in for Erin. OpenClaw is optional and later.
- Attack cases and evaluation runs for connected agents wait for the evaluation milestone (M6).

## Open questions

None.
