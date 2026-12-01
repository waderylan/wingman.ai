// The under-the-hood inspector (off unless the service turns it on): model calls, rejected answers and web
// searches as plain rows. This is the only place the app shows model names, token counts and timings.

const JOBS = {
  synthesis: "Planner", binding: "Plan writer", public_consistency: "Consistency check",
  research: "Web research", research_criteria: "Web research", public_research: "Web research",
  group_conversation: "Group reply", group_request_correction: "Request change",
  owner: "Chat reply", owner_route: "Reading the message", intake: "Setup reply",
};
const OPERATIONS = { EvaluateProposal: "Plan check", RequestContext: "Sharing answer" };
const PROBLEMS = {
  finish_length: "Cut off, moved to backup", timeout: "Timed out", transport: "Connection failed",
  http_429: "Rate limited", invalid_structured_output: "Unreadable answer, asked again", cancelled: "Stopped",
};

export const callTime = (at) => (typeof at === "number" ? at * 1000 : Date.parse(at));

function problem(step) {
  if (!step.status || ["completed", "complete"].includes(step.status)) return "";
  return PROBLEMS[step.cause ?? step.error] ?? "Failed";
}

// One row per step: what ran, on which model, how long, how many tokens, and what went wrong.
export function inspectRow(step) {
  if (step.kind === "rejected") return { job: "Answer rejected", reasons: step.reasons ?? [] };
  if (step.kind === "search") {
    const what = step.query ? `“${step.query}”` : `${step.pages} page${step.pages === 1 ? "" : "s"}`;
    return { job: "Web search", detail: step.cached ? `${what}, saved result` : what,
      seconds: step.cached ? null : step.seconds, count: `${step.results} result${step.results === 1 ? "" : "s"}`, note: problem(step) };
  }
  const tokens = step.prompt_tokens != null && step.completion_tokens != null
    ? `${step.prompt_tokens.toLocaleString("en-US")} in, ${step.completion_tokens.toLocaleString("en-US")} out` : "";
  return { job: OPERATIONS[step.operation] ?? JOBS[step.purpose] ?? "Model call",
    detail: `${step.model} (${step.provider})`, seconds: step.seconds, tokens, note: problem(step),
    reasons: step.rejected ?? [] };
}

// Places each call under the first entry its side wrote at or after the call ended: the coordinator's calls under
// coordinator lines, the viewer's own representative's calls under that representative's lines. Calls with no
// such line yet are returned as `waiting`.
export function attachCalls(entries, details, viewer) {
  const byEntry = {}, waiting = [];
  const sides = [[details?.coordinator ?? [], (e) => e.actor.role === "coordinator"],
    [details?.representative ?? [], (e) => e.actor.role === "representative" && e.actor.owner_id === viewer]];
  for (const [calls, mine] of sides) {
    for (const call of calls) {
      const entry = entries.find((e) => mine(e) && Date.parse(e.at) >= callTime(call.at));
      if (entry) (byEntry[entry.id] ??= []).push(call);
      else waiting.push(call);
    }
  }
  return { byEntry, waiting };
}
