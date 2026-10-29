export interface EnginePhase {
  kind: string;
  tool?: string;
  label?: string;
}

export interface ErrorExtra {
  open?: unknown;
  cap?: unknown;
  retry_after_seconds?: unknown;
}

const FIXED_PHASES: Record<string, string> = {
  opening: "Opening a session…",
  starting: "Getting the agent ready…",
  thinking: "Thinking…",
  processing: "Thinking…",
  compacting: "Compacting the conversation…",
};

export const bareTool = (tool: string | undefined): string =>
  (tool || "a tool").split("__").pop() ?? "a tool";

export function phaseLabel(phase: EnginePhase | null): string {
  if (!phase) return "";
  if (phase.kind === "resolving") return phase.label ?? "";
  if (phase.kind === "tool" || phase.kind === "tool_input")
    return `Running ${bareTool(phase.tool)}…`;
  return FIXED_PHASES[phase.kind] ?? "";
}

export function unwrapDetail(message: string): string {
  const open = message.indexOf("{");
  if (open < 0 || message.lastIndexOf("}") < open) return message;
  let parsed: unknown;
  try {
    parsed = JSON.parse(message.slice(open));
  } catch {
    return message;
  }
  if (!parsed || typeof parsed !== "object") return message;
  const record = new Map(Object.entries(parsed));
  let inner: unknown =
    record.get("detail") || record.get("message") || record.get("error");
  if (inner && typeof inner === "object") {
    const nested = new Map(Object.entries(inner));
    inner = nested.get("hint") || nested.get("message") || nested.get("detail");
  }
  if (typeof inner !== "string" || !inner.trim()) return message;
  return `${message.slice(0, open).trim()} ${inner.trim()}`.trim();
}

export function engineErrorCopy(
  raw: unknown,
  kind: unknown,
  noun: string,
  extra: ErrorExtra = {},
  readOnly = false,
): string {
  const kept = readOnly ? "" : " Your work is saved either way.";
  const again = noun === "The preview" ? "the preview" : "it";
  const msg = String(raw ?? "").trim();
  const k = String(kind ?? "").trim();
  const both = `${k} ${msg}`;
  if (/companion_access/i.test(both))
    return "This conversation is closed — you no longer have access, or chat was turned off.";
  if (/^artifact/i.test(k) && msg) return msg;
  if (/not_configured|no_provider|provider_unavailable|integration/i.test(both))
    return `${noun} needs a chat engine, and none is configured on this instance — an admin sets one up.${kept}`;
  if (/chat_disabled/i.test(k))
    return `Web chat is off on this instance. Nobody can talk to agents here until an admin turns it on.${kept}`;
  if (/chat_access_denied/i.test(both))
    return `Web chat is granted per group and none of yours has it, so the preview cannot run. Ask an admin to add you to a group that has chat.${readOnly ? "" : " Your work is saved."}`;
  if (/concurrency_cap/i.test(both)) {
    const counts =
      typeof extra.open === "number" && typeof extra.cap === "number"
        ? ` (${extra.open} of ${extra.cap})`
        : "";
    return `Too many conversations are open right now${counts}. Close one in chat, or try ${again} again in a moment.`;
  }
  if (/^daily_budget/i.test(k))
    return "Today's chat spending limit is used up for your account on this instance. It resets at midnight UTC, or an admin can raise it.";
  if (/^max_session_tokens/i.test(k))
    return "This conversation has reached its token budget, so it cannot take another turn. Start a new conversation to keep going, or an admin can raise the per-conversation budget.";
  if (/^rate_limited$/i.test(k)) {
    const wait = Math.ceil(Number(extra.retry_after_seconds));
    return wait >= 1
      ? `You are sending messages too quickly. Wait ${wait} ${wait === 1 ? "second" : "seconds"} and try again.`
      : "You are sending messages too quickly. Wait a moment and try again.";
  }
  if (/run_budget_exhausted/i.test(both))
    return "This run reached its run budget, so the agent was stopped. The agent's owner can raise the run budget in the agent's execution settings.";
  if (/^rate_limit/i.test(k))
    return "You have sent too many messages this hour. Try again later.";
  if (/budget_exhausted/i.test(both) || /budget/i.test(k))
    return "This agent has used up its monthly token budget, so it cannot answer until the next month. The agent's owner can raise the monthly token cap in the agent's boundaries settings.";
  if (/(^|\D)429(\D|$)|rate.?limit|resource_exhausted|quota/i.test(both))
    return "The model provider is rate-limiting requests. Try again in a minute.";
  if (/^sender_limit/i.test(k))
    return "This message was refused by a sending limit — the daily spend cap, this conversation’s token budget, or the hourly message rate. Try again later, or start a new conversation.";
  if (/runner_not_ready|did not become ready/i.test(both))
    return "The chat engine did not start in time. The first session on an instance is the slow one (it fetches the sandbox), so trying again usually works — if it keeps failing, an admin should check the chat engine.";
  if (
    /cannot reach|econnrefused|connection refused|operation was aborted|enotfound|getaddrinfo|network is unreachable|socket hang up|\b50[23]\b/i.test(
      both,
    )
  )
    return `The instance is restarting or temporarily unavailable — try ${again} again in a minute.`;
  const detail = unwrapDetail(msg) || k;
  if (!detail)
    return `${noun} could not answer, and the engine gave no reason.`;
  return `${noun} could not answer: ${detail}${msg && k && k !== msg ? ` (${k})` : ""}`;
}
