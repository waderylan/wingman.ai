# Assignment 4 Process Log

Rylan Wade, CSCI 599 Capstone Project: wingman.ai

## AI tools used

I used Claude Code (Opus 5.5 and Sonnet 5.5) and Codex (GPT-6.1 Sol) for research, implementation, review and deployment. The product runs on Nemotron 3.5 Super and MiniMax M3.1 Flash through Nebius and NVIDIA NIM, with Tavily for web search.

## Development narrative

I tried to plan as much as possible before having agents write any code. That worked, and it made this codebase less confusing than those of my last three assignments. I started with a project brief and a technical spec, then built in milestones: agent coordination first, followed by calendars and notes, permissions and the app. Using the app revealed problems that the tests had missed. In one case, answering a setup question with "agentic ai class. dec 1" lost the date and repeated the question. I had the conversation paths reworked, then added planning with self-correction, connected agents and a Cloud Run deployment.

## AI-generated code attribution

Coding agents were used to write all of the code.

## Verification narrative

I ran demos in the browser and reported anything that felt wrong. Separate subagents wrote held-out cases before the evaluation run. Planning passed 37 of 48 runs with no invalid agreements, and all three prompt-injection attacks were defended. A single planner that revises did about as well (32 of 39 against 31 of 39), so the advantages of my design are privacy, exact approval and recovery. A check of the live site also found that a new browser was signed in to another account. This was fixed and rechecked.

## What I learned

Passing tests did not mean the product was easy to use. Strict checks also made it brittle: a missing price could stop an entire plan. Permissions and approvals belong in code. Judgment calls, such as how firm someone's preference is, belong to the model, and the owner should be asked when a preference is flexible.

---

## Prompt loop: the tacos note

- **Prompt:** "I made a dinner for Alice and Bob. Alice wanted tacos, Bob has a private note saying they don't like Mexican food, and Bob's agent accepted anyway. The whole point is for agents to act on people's behalf, not second-guess them."
- **Generated:** the representative checks its owner's private notes against each plan and objects without sharing the note. I later asked for a spectrum instead of one rule: a firm limit gets an objection, and a mild dislike gets a question to the owner first.
- **Verified:** on the running app, Bob's agent objected to tacos over A2A, and the note's text was absent from all 68 coordinator documents. In a later held-out test, 171 of 180 firmness judgments were correct.

## Prompt loop: tests passed, chat did not work

- **Prompt:** "The agents feel brittle. Ordinary follow-ups get ignored, questions repeat, and technically valid responses make no progress. Passing tests have missed these everyday failures. Audit the whole project and find the root causes."
- **Generated:** an audit that reproduced the failures, then a rework of group setup, private chat, follow-up questions, saved writes and planning retries.
- **Verified:** during the audit, 317 backend tests passed while two real-model replays still dropped the topic and date. After the rework, 347 backend tests and seven real-model conversations with simulated owners passed.

## Development steps

| Date | Step |
| --- | --- |
| Nov 19 | Brief, spec and research notes |
| Nov 20–23 | Coordination, personal context, permissions, unfamiliar activities |
| Nov 24 | Consumer app rebuild and shared group conversation |
| Nov 28–29 | Planning with self-correction, conversation rework, web search |
| Nov 30–Dec 1 | Accounts, friends and connected agents |
| Dec 3–4 | Held-out evaluation and Cloud Run deployment |
| Dec 5 | Demo rehearsals and website session fix |
| Dec 7 | Injection attack rerun, project named wingman.ai |
