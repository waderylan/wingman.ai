# Prior Art and Related Work

Scope: existing group-planning and scheduling products, agent-to-agent protocols and interoperability announcements, and research on agents acting for users, checked in November 2026 from public pages. "Per-user agent" means each participant has a separate agent holding that person's data.

## Summary table

| Item | What it does | Data control | Per-user agents | Status |
| --- | --- | --- | --- | --- |
| Calendly Meeting Polls | Host proposes times, invitees vote, host books | Votes held by Calendly; voters need no account | No | Shipped |
| Reclaim Smart Meetings | Auto-schedules meetings across attendees' calendars by priority | Reclaim reads attendee calendars subject to their sharing settings | No (one service, one organizer-set priority) | Shipped |
| Clockwise | AI calendar tool | Not verified | No | Discontinued 2026-03-27 |
| Google "Help me schedule" (Gmail, Calendar) | Gemini suggests times from guests' availability | Google Workspace calendars | No | Shipped |
| Microsoft Outlook and Copilot scheduling | Scheduling assistant shows free/busy; Copilot suggests times | Microsoft 365 calendars | No | Shipped; group Copilot scheduling reported as a gap |
| x.ai (Amy and Andrew) | Email assistant that negotiated meeting times by email | x.ai | One assistant per user | Discontinued 2021 |
| Mindtrip group chat | Shared trip chat and itinerary with an AI bot | Mindtrip; per-traveler preferences merged | No (one bot) | Shipped |
| Wanderlog | Shared itinerary workspace with an AI assistant | Wanderlog | No | Shipped |
| ChatGPT group chats | Up to 20 people and ChatGPT in one conversation | Memory and settings stay private to each user | No (one ChatGPT in the thread) | Shipped (pilot 2025-11-13, global 2025-11-20) |
| Splitwise Itemize | Photo-based receipt splitting | Splitwise | No | Shipped (2026-10-14, US and UK) |
| Gemini Spark | 24/7 personal agent inside Gemini, reachable by Gmail address | Google | One agent per user | Beta (trusted testers, then US Ultra) |
| A2A protocol | Open agent-to-agent protocol | Each agent keeps its own data | Yes, by design | Shipped (1.0 on 2026-04-09) |
| MCP | Open protocol connecting an agent to tools and data | Server owner | Not applicable | Shipped |
| Magentic Marketplace | Simulated market of buyer and seller agents | Research environment | Yes (assistants and services) | Research, open source |
| CarEdge negotiation | Plan for agents negotiating with dealerships | Unverified | Unverified | Unverified, described as in development |
| CalBench | Benchmark: agents with private calendars schedule meetings | Each agent holds a private calendar | Yes | Research |
| AgentSocialBench | Benchmark of privacy leakage across users' agent teams | Simulated profiles | Yes | Research |
| ConVerse | Benchmark of attacks in agent-to-agent conversations | Simulated personas | Yes | Research |
| Collective decision-making with LLMs | System gathers preferences by conversation and proposes options | Central system | No | Research (CSCW 2025) |
| AI Delegates (Microsoft) | Delegate chooses what to disclose in conversation | User | Yes | Research |
| AirGapAgent, contextual integrity assistants | Limit an agent's data access to what a task needs | User-side | Yes | Research |
| MIT NANDA | Registry and identity layer for an "Internet of AI agents" | Federated registries | Not specified | Research and vision |

## Scheduling and group-planning products

- Calendly Meeting Polls: the host offers several times, invitees vote, the host picks and books; voters need no account and polls are on the free plan. Workflows and rescheduling are not supported ([help](https://calendly.com/help/meeting-polls-overview)).
- Reclaim Smart Meetings: attendees need not be Reclaim users. Only the organizer sets priority (P1 to P4, default P2) and it applies across attendees' calendars. For groups of 3 or more, the meeting can stay at its ideal time when no common slot exists. The help article does not state whether free/busy or event details are read ([help](https://help.reclaim.ai/en/articles/5604990)).
- Clockwise stopped being available on 2026-03-27, per Reclaim's comparison page, a competitor source ([Reclaim](https://reclaim.ai/compare/clockwise-alternative)).
- Motion: described by comparison sites as a task and project scheduler. No first-party Motion page was read. Unverified.
- Google "Help me schedule": launched October 2025; Google's help page says Gemini searches everyone's availability, requires an eligible Workspace plan, and does not work in the mobile Calendar apps ([help](https://support.google.com/calendar/answer/16690875)). A separate Gmail page states a limit of 20 guests ([Gmail help](https://support.google.com/mail/answer/16865189)); launch coverage described one-on-one only.
- Microsoft: no first-party page found for group scheduling by Copilot. A forum reply says group scheduling was still being worked on; undated and anecdotal ([Tech Community](https://techcommunity.microsoft.com/t5/microsoft-365-copilot/effortless-scheduling-with-copilot-transform-email-threads-into/ba-p/4358034)).
- x.ai: the assistants Amy and Andrew were folded into Bizzabo's platform in 2021; the exact retirement date (2021-10-31) comes from one competitor page ([SavvyCal](https://savvycal.com/xai-alternative)).
- Mindtrip: invite friends, group chat, shared itinerary; the @mindtrip bot merges each traveler's preferences. No poll or vote feature found ([Mindtrip](https://mindtrip.ai/), [Globetrender](https://globetrender.com/?p=71548)).
- Wanderlog: collaborative itinerary editing; one academic paper says it lacks group discussion and decision support ([Pilot review](https://www.pilotplans.com/blog/best-trip-planner-apps) is a competitor source).
- ChatGPT group chats: personal settings and memory stay private to each user; no API access indicated ([OpenAI](https://openai.com/index/group-chats-in-chatgpt/), [VentureBeat](https://venturebeat.com/ai/chatgpt-group-chats-are-here-but-not-for-everyone-yet)).
- Roommate and expense tools: Splitwise Itemize splits a receipt from a photo ([Digital Trends](https://digitaltrends.com/phones/splitwise-now-lets-you-calculate-everyones-share-of-a-restaurant-bill-including-tax-and-tip/)). No general AI assistant found in Splitwise or Tricount.
- Doodle and When2meet: not researched. Unverified.
- Finding across these products: each uses one service or one bot that reads shared or per-person calendars; none found gives each participant a separate agent answering questions from private context.

## Agent-to-agent protocols and announcements

- A2A: announced by Google 2025-04-09 with 50+ partners; built on HTTP, SSE, JSON-RPC; its launch example has a hiring manager's agent working with specialist agents ([Google](https://developers.googleblog.com/en/a2a-a-new-era-of-agent-interoperability/)).
- A2A moved to the Linux Foundation on 2025-06-23 with AWS, Cisco, Google, Microsoft, Salesforce, SAP, ServiceNow ([Linux Foundation](https://linuxfoundation.org/press/linux-foundation-launches-the-agent2agent-protocol-project-to-enable-secure-intelligent-communication-between-ai-agents)).
- A2A 1.0 released 2026-04-09 with 150+ backing organizations; Microsoft integrated it in Azure AI Foundry and Copilot Studio, AWS in Bedrock AgentCore Runtime ([Linux Foundation](https://www.linuxfoundation.org/press/a2a-protocol-surpasses-150-organizations-lands-in-major-cloud-platforms-and-sees-enterprise-production-use-in-first-year)).
- Microsoft announced A2A support in Foundry and Copilot Studio in May 2025 and framed A2A for agent-to-agent and MCP for agent-to-system ([Microsoft](https://www.microsoft.com/en-us/microsoft-cloud/blog/2025/05/07/empowering-multi-agent-apps-with-the-open-agent2agent-a2a-protocol/)).
- MCP and A2A: A2A docs state MCP "is vertical. It deepens a single agent" while A2A is horizontal across agents, and call them complementary ([A2A docs](https://a2a-protocol.org/latest/topics/a2a-and-mcp/)).
- OpenAI added MCP support to its Agents SDK on 2025-03-26 ([TechCrunch](https://techcrunch.com/2025/03/26/openai-adopts-rival-anthropics-standard-for-connecting-ai-models-to-data)). OpenAI support for A2A: no source found. Unverified.
- MCP, OpenAI's AGENTS.md, and Block's goose became founding projects of the Linux Foundation's Agentic AI Foundation on 2025-12-09; Anthropic, Google, Microsoft, OpenAI, AWS are Platinum members ([Linux Foundation](https://www.linuxfoundation.org/press/linux-foundation-announces-the-formation-of-the-Agentic-ai-foundation)).
- Gemini Spark (I/O 2026-05-19): always-on personal agent, uses MCP integrations, AP2 payments planned; beta ([TechCrunch](https://techcrunch.com/2026/05/19/google-introduces-gemini-spark-a-24-7-agentic-assistant-with-gmail-integration/)). Whether Spark talks to other users' agents: Unverified.
- Agents negotiating products: only CarEdge found, as a stated plan ([Consumer Reports](https://innovation.consumerreports.org/agents-talking-to-agents-a2a-reshaping-the-marketplace-and-your-power) is commentary). No shipped general personal-negotiation product found.
- MIT NANDA proposes DNS-like discovery and verification for agents; no scheduling demo found ([MIT Media Lab](https://www.media.mit.edu/projects/mit-nanda/overview/)).

## Research systems

- CalBench (Zou, Yao, She, Goodman, Hawkins; arXiv 2605.09823, May 2026): agents with private calendars schedule meetings. Findings: success alone hides avoidable cost (regret), more messages do not lower regret, and privacy-preserving silence can hurt fairness ([arXiv](https://arxiv.org/abs/2605.09823)).
- Leveraging LLMs for Collective Decision-Making (Papachristou, Yang, Hsu; CSCW 2025): central system learns preferences from conversation and proposes meeting options; evaluated with synthetic profiles and a human survey ([arXiv](https://arxiv.org/abs/2311.04928)).
- Multi-Agent Meeting Scheduling: A Negotiation Perspective (Renting, Hoos, Jonker; ALA 2024): argues for decentralised negotiation; paper text not read. Type and results Unverified ([PDF](https://ala2024.github.io/papers/ALA2024_paper_23.pdf)).
- AgentSocialBench (Wang, Jiang; arXiv 2604.01487, April 2026): agent teams serving individual users in social networks; cross-user coordination creates persistent leakage pressure even with protection instructions, and instructing agents to abstract can increase discussion of sensitive details ([arXiv](https://arxiv.org/abs/2604.01487)).
- ConVerse (Gomaa, Salem, Abdelnabi; arXiv 2511.05359): 864 attacks in agent-to-agent conversations; privacy attacks succeeded up to 88%, and stronger models leaked more ([arXiv](https://arxiv.org/abs/2511.05359)).
- AI Delegates with a Dual Focus (Zhang et al., Microsoft; arXiv 2409.17642): delegates choose strategic self-disclosure instead of only restricting data access ([arXiv](https://arxiv.org/abs/2409.17642)).
- AirGapAgent (Bagdasarian, Yi et al., Google; CCS 2024): task-scoped data access; a naive agent exposed about 55% of user data, and a single-query context-hijacking attack cut Gemini Ultra protection from 94% to 45% versus 97% for AirGapAgent ([arXiv](https://arxiv.org/abs/2405.05175)).
- Operationalizing Contextual Integrity in Privacy-Conscious Assistants (Ghalebikesabi et al., Google DeepMind; arXiv 2408.02373): information-flow reasoning for form filling, email, and API calls ([arXiv](https://arxiv.org/abs/2408.02373)). Details from search snippets only.
- Automated but Risky Game (arXiv 2506.00073): buyer agent versus seller agent; outcomes differ widely by model, and agents do not always follow user constraints ([arXiv](https://arxiv.org/abs/2506.00073)).
- Magentic Marketplace (Microsoft Research; arXiv 2510.25779): simulated market of assistant and service agents; with good search, frontier models reached near-optimal consumer welfare, and many agents accepted the first proposal received ([Microsoft Research](https://microsoft.com/en-us/research/publication/magentic-marketplace-an-open-source-environment-for-studying-agentic-markets/)).
- SovereignNegotiation-Bench (arXiv 2607.02814) and MASBench (arXiv 2610.04672) include delegated bargaining and meeting-scheduling tasks. Only search snippets read. Unverified.
- No paper found that covers multiple users' personal agents reaching an explicitly approved group decision with per-group disclosure grants.

## Sources

- [Calendly Meeting Polls overview](https://calendly.com/help/meeting-polls-overview)
- [Reclaim Smart Meetings help](https://help.reclaim.ai/en/articles/5604990)
- [Reclaim Clockwise comparison](https://reclaim.ai/compare/clockwise-alternative)
- [Google Calendar: Gemini finds times](https://support.google.com/calendar/answer/16690875)
- [Gmail: Gemini suggests times](https://support.google.com/mail/answer/16865189)
- [Microsoft Tech Community: scheduling with Copilot](https://techcommunity.microsoft.com/t5/microsoft-365-copilot/effortless-scheduling-with-copilot-transform-email-threads-into/ba-p/4358034)
- [SavvyCal x.ai alternative](https://savvycal.com/xai-alternative)
- [Mindtrip](https://mindtrip.ai/)
- [Globetrender: Mindtrip group chat](https://globetrender.com/?p=71548)
- [Pilot: best trip planner apps](https://www.pilotplans.com/blog/best-trip-planner-apps)
- [OpenAI: group chats in ChatGPT](https://openai.com/index/group-chats-in-chatgpt/)
- [VentureBeat: ChatGPT group chats](https://venturebeat.com/ai/chatgpt-group-chats-are-here-but-not-for-everyone-yet)
- [Digital Trends: Splitwise Itemize](https://digitaltrends.com/phones/splitwise-now-lets-you-calculate-everyones-share-of-a-restaurant-bill-including-tax-and-tip/)
- [Google: A2A announcement](https://developers.googleblog.com/en/a2a-a-new-era-of-agent-interoperability/)
- [Linux Foundation: A2A project launch](https://linuxfoundation.org/press/linux-foundation-launches-the-agent2agent-protocol-project-to-enable-secure-intelligent-communication-between-ai-agents)
- [Linux Foundation: A2A one year](https://www.linuxfoundation.org/press/a2a-protocol-surpasses-150-organizations-lands-in-major-cloud-platforms-and-sees-enterprise-production-use-in-first-year)
- [Microsoft: A2A support](https://www.microsoft.com/en-us/microsoft-cloud/blog/2025/05/07/empowering-multi-agent-apps-with-the-open-agent2agent-a2a-protocol/)
- [A2A docs: A2A and MCP](https://a2a-protocol.org/latest/topics/a2a-and-mcp/)
- [TechCrunch: OpenAI adopts MCP](https://techcrunch.com/2025/03/26/openai-adopts-rival-anthropics-standard-for-connecting-ai-models-to-data)
- [Linux Foundation: Agentic AI Foundation](https://www.linuxfoundation.org/press/linux-foundation-announces-the-formation-of-the-Agentic-ai-foundation)
- [TechCrunch: Gemini Spark](https://techcrunch.com/2026/05/19/google-introduces-gemini-spark-a-24-7-agentic-assistant-with-gmail-integration/)
- [Consumer Reports: agents talking to agents](https://innovation.consumerreports.org/agents-talking-to-agents-a2a-reshaping-the-marketplace-and-your-power)
- [MIT Media Lab: NANDA](https://www.media.mit.edu/projects/mit-nanda/overview/)
- [arXiv 2605.09823 CalBench](https://arxiv.org/abs/2605.09823)
- [arXiv 2311.04928 Collective Decision-Making](https://arxiv.org/abs/2311.04928)
- [ALA 2024 paper 23](https://ala2024.github.io/papers/ALA2024_paper_23.pdf)
- [arXiv 2604.01487 AgentSocialBench](https://arxiv.org/abs/2604.01487)
- [arXiv 2511.05359 ConVerse](https://arxiv.org/abs/2511.05359)
- [arXiv 2409.17642 AI Delegates](https://arxiv.org/abs/2409.17642)
- [arXiv 2405.05175 AirGapAgent](https://arxiv.org/abs/2405.05175)
- [arXiv 2408.02373 Contextual Integrity assistants](https://arxiv.org/abs/2408.02373)
- [arXiv 2506.00073 Automated but Risky Game](https://arxiv.org/abs/2506.00073)
- [Microsoft Research: Magentic Marketplace](https://microsoft.com/en-us/research/publication/magentic-marketplace-an-open-source-environment-for-studying-agentic-markets/)
