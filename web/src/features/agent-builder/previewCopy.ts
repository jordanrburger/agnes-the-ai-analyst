import { pluralize } from '../../patterns/pluralize'
export const PREVIEW_NOUN = 'The preview'

export interface ErrorExtra {
  open?: unknown
  cap?: unknown
  retry_after_seconds?: unknown
}

export type PreviewPhase =
  | { kind: 'resolving'; label: string }
  | { kind: 'opening' | 'starting' | 'thinking' | 'processing' | 'compacting' }
  | { kind: 'tool' | 'tool_input'; tool?: string | null }

export interface RanTool {
  id: string | null
  tool: string
}

export const PRE_PERSIST_KINDS = /^(daily_budget|max_session_tokens|rate_limit)$/i

export const bareTool = (tool: string | null | undefined): string =>
  (tool || 'a tool').split('__').pop() || 'a tool'

const PHASE_LABELS: Record<
  'opening' | 'starting' | 'thinking' | 'processing' | 'compacting',
  string
> = {
  opening: 'Opening a session…',
  starting: 'Getting the agent ready…',
  thinking: 'Thinking…',
  processing: 'Thinking…',
  compacting: 'Compacting the conversation…',
}

export function phaseLabel(phase: PreviewPhase | null): string {
  if (!phase) return ''
  if (phase.kind === 'resolving') return phase.label
  if (phase.kind === 'tool' || phase.kind === 'tool_input')
    return `Running ${bareTool(phase.tool)}…`
  return PHASE_LABELS[phase.kind]
}

export function activityTrail(ran: readonly RanTool[]): string {
  const counts = new Map<string, number>()
  for (const call of ran) counts.set(call.tool, (counts.get(call.tool) ?? 0) + 1)
  if (counts.size === 0) return ''
  const sameBare = new Map<string, number>()
  for (const tool of counts.keys()) {
    const bare = bareTool(tool)
    sameBare.set(bare, (sameBare.get(bare) ?? 0) + 1)
  }
  const names = [...counts].map(([tool, n]) => {
    const name = (sameBare.get(bareTool(tool)) ?? 0) > 1 ? tool : bareTool(tool)
    return n > 1 ? `${name} ×${n}` : name
  })
  return `ran ${names.join(', ')}`
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const innerText = (value: unknown): unknown => {
  if (!isRecord(value)) return value
  return value.hint || value.message || value.detail
}

export function unwrapDetail(message: string): string {
  const open = message.indexOf('{')
  if (open < 0 || message.lastIndexOf('}') < open) return message
  let parsed: unknown
  try {
    parsed = JSON.parse(message.slice(open))
  } catch {
    return message
  }
  if (!isRecord(parsed)) return message
  const inner = innerText(parsed.detail || parsed.message || parsed.error)
  if (typeof inner !== 'string' || !inner.trim()) return message
  return `${message.slice(0, open).trim()} ${inner.trim()}`.trim()
}

const countsOf = (extra: ErrorExtra | undefined) =>
  typeof extra?.open === 'number' && typeof extra.cap === 'number'
    ? ` (${extra.open} of ${extra.cap})`
    : ''

const UNREACHABLE =
  /cannot reach|econnrefused|connection refused|operation was aborted|enotfound|getaddrinfo|network is unreachable|socket hang up|\b50[23]\b/i

export function errorCopy(
  raw: string | null | undefined,
  kind: string | null | undefined,
  noun: string = PREVIEW_NOUN,
  extra?: ErrorExtra,
  readOnly = false,
): string {
  const kept = readOnly ? '' : ' Your work is saved either way.'
  const again = noun === PREVIEW_NOUN ? 'the preview' : 'it'
  const msg = String(raw ?? '').trim()
  const k = String(kind ?? '').trim()
  const both = `${k} ${msg}`
  if (/companion_access/i.test(both))
    return 'This conversation is closed — you no longer have access, or chat was turned off.'
  if (/^artifact/i.test(k) && msg) return msg
  if (/not_configured|no_provider|provider_unavailable|integration/i.test(both))
    return `${noun} needs a chat engine, and none is configured on this instance — an admin sets one up.${kept}`
  if (/chat_disabled/i.test(k))
    return `Web chat is off on this instance. Nobody can talk to agents here until an admin turns it on.${kept}`
  if (/chat_access_denied/i.test(both))
    return `Web chat is granted per group and none of yours has it, so the preview cannot run. Ask an admin to add you to a group that has chat.${readOnly ? '' : ' Your work is saved.'}`
  if (/concurrency_cap/i.test(both))
    return `Too many conversations are open right now${countsOf(extra)}. Close one in chat, or try ${again} again in a moment.`
  if (/^daily_budget/i.test(k))
    return "Today's chat spending limit is used up for your account on this instance. It resets at midnight UTC, or an admin can raise it."
  if (/^max_session_tokens/i.test(k))
    return 'This conversation has reached its token budget, so it cannot take another turn. Start a new conversation to keep going, or an admin can raise the per-conversation budget.'
  if (/^rate_limited$/i.test(k)) {
    const wait = Math.ceil(Number(extra?.retry_after_seconds))
    return wait >= 1
      ? `You are sending messages too quickly. Wait ${pluralize(wait, 'second')} and try again.`
      : 'You are sending messages too quickly. Wait a moment and try again.'
  }
  if (/run_budget_exhausted/i.test(both))
    return "This run reached its run budget, so the agent was stopped. The agent's owner can raise the run budget in the agent's execution settings."
  if (/^rate_limit/i.test(k)) return 'You have sent too many messages this hour. Try again later.'
  if (/budget_exhausted/i.test(both) || /budget/i.test(k))
    return "This agent has used up its monthly token budget, so it cannot answer until the next month. The agent's owner can raise the monthly token cap in the agent's boundaries settings."
  if (/(^|\D)429(\D|$)|rate.?limit|resource_exhausted|quota/i.test(both))
    return 'The model provider is rate-limiting requests. Try again in a minute.'
  if (/^sender_limit/i.test(k))
    return 'This message was refused by a sending limit — the daily spend cap, this conversation’s token budget, or the hourly message rate. Try again later, or start a new conversation.'
  if (/runner_not_ready|did not become ready/i.test(both))
    return 'The chat engine did not start in time. The first session on an instance is the slow one (it fetches the sandbox), so trying again usually works — if it keeps failing, an admin should check the chat engine.'
  if (UNREACHABLE.test(both))
    return `The instance is restarting or temporarily unavailable — try ${again} again in a minute.`
  const detail = unwrapDetail(msg) || k
  if (!detail) return `${noun} could not answer, and the engine gave no reason.`
  return `${noun} could not answer: ${detail}${msg && k && k !== msg ? ` (${k})` : ''}`
}

export function sessionStartError(
  status: number,
  detail: { kind?: string; hint?: string } & ErrorExtra,
  noun: string = PREVIEW_NOUN,
  readOnly = false,
): string {
  if (detail.kind) return errorCopy(detail.hint, detail.kind, noun, detail, readOnly)
  if (detail.hint) return detail.hint
  return status === 401 || status === 403
    ? 'Chat is not enabled on your account — an admin grants it to your group.'
    : `Could not start a preview session (HTTP ${status}).`
}
