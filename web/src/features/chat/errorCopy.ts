import { ApiError } from '../../api/errors'
import type { NoticeTone } from './model'
import { pluralize } from '../../patterns/pluralize'

export const MODEL_BUSY_COPY =
  'The AI model is busy, so this answer stopped. Nothing is wrong on your side.'

export const answerBrokeCopy = (brand: string) =>
  `${brand} couldn't finish this answer. Nothing is wrong on your side, so you can ask again.`

export const chatLimitReached = (cap: number | null) =>
  `You've reached the limit of ${cap ? `${pluralize(cap, 'chat')} running` : 'chats running'} at once.`

export const chatLimitCopy = (cap: number | null) =>
  `${chatLimitReached(cap)} Your question is back in the box.`

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

export const chatLimitOf = (error: unknown): number | null => {
  const body = error instanceof ApiError && isRecord(error.detail) ? error.detail : null
  const inner = body && isRecord(body.detail) ? body.detail : body
  const cap = inner?.cap ?? body?.cap
  return typeof cap === 'number' && cap > 0 ? cap : null
}

const say = (brand: string) => ({
  restarting: `${brand} is restarting… Your conversation is saved. It will continue as soon as it is back.`,
  restarted: `${brand} is back. Your conversation is saved.`,
  updated: `${brand} has been updated. Reload to use the new version. Your conversation is saved.`,
  conversationCap:
    'You already have the maximum number of conversations running. ' +
    'Wait for one to finish, or delete it, then try again.',
  conversationCapUndelivered:
    `${brand} didn't get this message: you already have as many conversations running as you can at once. ` +
    'Once one of them finishes, or you stop it, ask again.',
  monthlyBudget:
    'This agent has used up its monthly token budget, so it cannot answer until the next month. ' +
    "The agent's owner can raise the monthly token cap in the agent's boundaries settings.",
  senderThrottle:
    "You're sending messages faster than this workspace allows. Wait a few minutes and try again.",
  upstreamRateLimit:
    'The AI model is busy right now. Nothing is wrong on your side, so try again in a moment.',
  modelBusy: MODEL_BUSY_COPY,
  modelUnreachable: `The AI model didn't respond, so ${brand} couldn't answer. Nothing is wrong on your side. Try again in a minute.`,
  instanceUnavailable:
    'This workspace is restarting or temporarily unavailable — try again in a minute.',
  runBudget:
    'This run reached its run budget, so the agent was stopped. ' +
    "The agent's owner can raise the run budget in the agent's execution settings.",
  rateLimited: "You're sending messages too quickly. Wait a moment and try again.",
  turnPaused:
    'This answer was paused to prevent runaway spend: it was using an unusually large amount of AI in one go. ' +
    'Any background tasks it had started were stopped. ' +
    'Send "continue" to pick up where it left off.',
  turnPausedWithAction:
    'This answer was paused to prevent runaway spend: it was using an unusually large amount of AI in one go. ' +
    'Any background tasks it had started were stopped. Continue picks up where it left off.',
  undeliveredSubmit: `Your last message did not reach ${brand}. It is marked as not sent — use Resend to try again, or Discard it.`,
  undeliveredSubmitPersisted: `Your message was saved, but ${brand} did not receive it. Send it again if you still want an answer.`,
  noAnswerStopWithAction: `You didn't answer in time, so ${brand} stopped here. Reply with your answer, or pick up from this point.`,
  contextExhausted:
    `This conversation has grown too long for the AI model to read, so ${brand} could not answer. ` +
    'Start a new chat to keep going. If you attached or pasted a lot of text, attach less or upload it as a file.',
  messageTooLong:
    'This message is too long to send. Shorten it, or attach long text as a file instead.',
})

export const PLUGINS_UNVERIFIABLE = 'session_plugins_unverifiable'

export const CONTINUE_WITHOUT_PLUGINS = 'continue_without_plugins'

export const PLUGINS_UNVERIFIABLE_NOTICE = "This conversation can't continue right now."

export const PLUGINS_UNVERIFIABLE_COPY =
  "This conversation's plugins can't be checked right now. You can continue without plugins, or try again later."

const WITHOUT_PLUGINS_DETAIL =
  'If you continue without plugins, the agent works without its skills and plugins until the check works again.'

export const pluginCheckDetail = (rawMessage: string, withoutPlugins: boolean) =>
  [rawMessage.trim() || PLUGINS_UNVERIFIABLE_COPY, withoutPlugins ? WITHOUT_PLUGINS_DETAIL : '']
    .filter(Boolean)
    .join(' ')

export const PLUGIN_CHECK_FAILED_COPY =
  "Couldn't change this conversation to continue without plugins. Try again in a moment."

export const SESSION_READ_ONLY_COPY =
  "This conversation can't continue because its plugins could not be matched to your current plugin access. Its history and saved files remain readable; start a new conversation to keep working."

const READ_ONLY_COPY: Readonly<Record<string, string>> = {
  session_plugins_changed: SESSION_READ_ONLY_COPY,
  agent_deleted:
    "This conversation's agent was deleted. Its history remains readable; start a new conversation to keep working.",
  session_awaiting_import:
    'This conversation was started before chat on this instance was upgraded, and its files have not been moved over yet. Its history stays readable; start a new conversation to keep working.',
  computers_disabled:
    'Computers are turned off on this instance, so this conversation, which ran on a computer, cannot continue. Its history stays readable; start a new conversation to keep working.',
}

export const readOnlyCopy = (kind: string | null | undefined): string =>
  (kind && Object.hasOwn(READ_ONLY_COPY, kind) ? READ_ONLY_COPY[kind] : undefined) ??
  SESSION_READ_ONLY_COPY

export const RECONNECT_FAILED_COPY =
  'Could not get back to this conversation. Your saved messages are still available — reload the page to reconnect.'

export const STALE_PROBLEM_COPY =
  'A problem was reported. Your saved messages are still available; try continuing here.'

export const START_FAILED_COPY =
  'This conversation could not start right now. Nothing is wrong on your side — try again in a moment or reload the page.'

export const QUIESCE_COPY: Readonly<Record<string, string>> = {
  chat_turn_quiescing: 'Finishing the interrupted answer…',
  chat_owned_elsewhere: 'Reconnecting to the server that runs this conversation…',
  takeover_deferred: 'Reconnecting to the server that runs this conversation…',
  server_upgrading: 'Connection interrupted. Reconnecting…',
}

export interface ErrorCopyOptions {
  canResume?: boolean
  persisted?: boolean
  retryAfterSeconds?: number | null
}

const MODEL_SILENT = /failed to get response from the ai model|native model http/i
const TRANSIENT =
  /(^|\D)(429|529)(\D|$)|overloaded|turn_paused|rate.?limit|resource_exhausted|quota|concurrency_cap|job_session_busy|context_clear_refused|budget|server_restarting|restarting|timeout|timed out|max_session_tokens|cannot reach|econnrefused|connection refused|operation was aborted|enotfound|getaddrinfo|network is unreachable|socket hang up|delivery_failed/i
const ACTIONABLE =
  /(^|\D)(40[0-9]|41[0-9]|42[0-9])(\D|$)|too large|too big|not allowed|unsupported|access_denied|forbidden|csrf|validation_failed|invalid|no header|\blimit\b|\bmaximum\b|\bup to\b|\baccepted\b|not_configured|no_provider|provider_unavailable|not configured|unknown command/i
const FAULT = /(^|\D)5\d\d(\D|$)|subprocess_crashed|signal \d|crashed|internal/i

const ENGINE_MISSING = /not_configured|no_provider|provider_unavailable|integration/i

export const isEngineMissing = (raw: string, kind: string) => ENGINE_MISSING.test(`${kind} ${raw}`)

export const ENGINE_SETUP_HREF = '/admin/server-config/ai'

export const openEngineSetup = () => window.location.assign(ENGINE_SETUP_HREF)

export const engineMissingCopy = (brand: string) =>
  `Chat isn't set up on this instance yet, so ${brand} can't answer. Your question is saved.`

export const isReadOnlyKind = (kind: string | null | undefined) =>
  !!kind && Object.hasOwn(READ_ONLY_COPY, kind)

export const canResumeError = (kind: string, resumable: boolean | null | undefined) =>
  /human_input_timeout|turn_paused/i.test(kind) && resumable === true

export const chatErrorTone = (raw: string, kind: string): NoticeTone => {
  if (kind === PLUGINS_UNVERIFIABLE) return 'warn'
  if (/human_input_timeout|turn_paused|^server_restarting$/i.test(kind)) return 'info'
  const text = `${kind} ${raw}`
  if (TRANSIENT.test(text) || MODEL_SILENT.test(text)) return 'warn'
  if (FAULT.test(text)) return 'error'
  if (ACTIONABLE.test(text)) return 'warn'
  return 'error'
}

const NOT_RETRYABLE =
  /human_input_timeout|turn_paused|delivery_failed|context_exhausted|message_too_long|message_empty|agent_access|companion_access|session_plugins_changed|session_plugins_unverifiable|agent_deleted|session_awaiting_import|computers_disabled|session_tokens|daily_budget|budget|job_session_busy|^artifact|^selection_/i

export const RESTARTING_NOTICE_ID = 'restarting'

export const restartedCopy = (brand: string) => say(brand).restarted
export const updatedCopy = (brand: string) => say(brand).updated

export const chatErrorRetryable = (kind: string) =>
  kind.trim() !== 'server_restarting' && !NOT_RETRYABLE.test(kind.trim())

const repeatsShownCopy = (raw: string, shown: string) => !!raw.trim() && raw.trim() === shown.trim()

export const chatErrorDetail = (raw: string, kind: string, shown: string) => {
  if (repeatsShownCopy(raw, shown)) return ''
  return kind && raw ? `${kind}: ${raw}` : kind || raw
}

const rateLimitedCopy = (
  retryAfterSeconds: number | null | undefined,
  sentence: string,
  fallback: string,
) => {
  if (typeof retryAfterSeconds === 'number' && retryAfterSeconds >= 1) {
    const seconds = Math.ceil(retryAfterSeconds)
    return `You're sending messages too quickly. Wait ${pluralize(seconds, 'second')} and try again.`
  }
  return sentence || fallback
}

export const chatErrorCopy = (
  brand: string,
  rawMessage: string,
  rawKind: string,
  opts: ErrorCopyOptions = {},
): string => {
  const msg = rawMessage.trim()
  const k = rawKind.trim()
  const both = `${k} ${msg}`
  const words = say(brand)
  if (isReadOnlyKind(k)) return msg || readOnlyCopy(k)
  if (k === PLUGINS_UNVERIFIABLE) return msg || PLUGINS_UNVERIFIABLE_COPY
  const unknownCmd = /unknown command:\s*(\/?[\w:.-]+)/i.exec(both)
  if (unknownCmd) {
    return (
      `There is no ${unknownCmd[1]} command in this chat. Check the spelling, and that the skill is in your Library and turned on for you — ` +
      'a chat already open will not see one saved since it started, so start a new chat after turning it on.'
    )
  }
  if (/^server_restarting$/i.test(k)) return words.restarting
  if (/^turn_paused$/i.test(k))
    return opts.canResume ? words.turnPausedWithAction : msg || words.turnPaused
  if (/human_input_timeout/i.test(k)) {
    if (opts.canResume) return words.noAnswerStopWithAction
    return (
      msg ||
      `You didn't answer in time, so ${brand} stopped here. Reply and it will pick up from this point.`
    )
  }
  if (/delivery_failed/i.test(k)) {
    return opts.persisted ? words.undeliveredSubmitPersisted : words.undeliveredSubmit
  }
  if (/^artifact/i.test(k) && msg) return msg
  if (/^agent_(paused|owner_deactivated)$/i.test(k) && msg) return msg
  if (/^job_session_busy$/i.test(k) && msg) return msg
  if (/^computer_start_failed$/i.test(k) && msg) return msg
  if (/^context_clear_refused$/i.test(k) && msg) return msg
  if (/^context_exhausted$/i.test(k)) return words.contextExhausted
  if (/^message_(too_long|empty)$/i.test(k)) return msg || words.messageTooLong
  if (/^rate_limited$/i.test(k))
    return rateLimitedCopy(opts.retryAfterSeconds, msg, words.rateLimited)
  if (/^run_budget_exhausted$/i.test(k)) return words.runBudget
  if (isEngineMissing(msg, k)) return engineMissingCopy(brand)
  if (/concurrency_cap/i.test(both))
    return opts.persisted ? words.conversationCapUndelivered : words.conversationCap
  if (/max_session_tokens/i.test(both)) {
    return (
      "This conversation has reached its token budget, so it can't take another turn. " +
      'Start a new conversation to keep going. An admin can raise the per-conversation budget.'
    )
  }
  if (/daily_budget/i.test(both)) {
    return "You've reached your daily spend cap on this instance. Try again tomorrow, or ask an admin to raise it."
  }
  if (/rate_limit/i.test(k)) return words.senderThrottle
  if (/run_budget_exhausted/i.test(both)) return words.runBudget
  if (/budget_exhausted/i.test(both) || /budget/i.test(k)) return words.monthlyBudget
  if (/(^|\D)(429|529)(\D|$)|rate.?limit|resource_exhausted|quota|overloaded/i.test(both)) {
    return words.modelBusy
  }
  if (MODEL_SILENT.test(both)) {
    return words.modelUnreachable
  }
  if (/runner_not_ready|did not become ready/i.test(both)) {
    return (
      'The chat engine did not start in time. The first conversation after a restart is the slow one, so trying again usually works — ' +
      'if it keeps failing, ask an admin to check the chat engine.'
    )
  }
  if (
    /cannot reach|econnrefused|connection refused|operation was aborted|enotfound|getaddrinfo|network is unreachable|socket hang up|\b50[23]\b/i.test(
      both,
    )
  ) {
    return words.instanceUnavailable
  }
  if (/timeout|timed out/i.test(both)) {
    return 'That took too long and was stopped. Try a narrower question, or ask again.'
  }
  return answerBrokeCopy(brand)
}

export const AGENT_START_FALLBACK = 'Could not start a chat with that agent.'

export const agentStartMessage = (brand: string, code: string, message: string): string => {
  if (code === 'concurrency_cap') return say(brand).conversationCap
  if (code || message.includes('429')) return chatErrorCopy(brand, message, code)
  return AGENT_START_FALLBACK
}

export const ARTIFACT_START_FALLBACK =
  'Could not open a conversation about this artifact — you may not have access to it.'

export const artifactStartMessage = (brand: string, code: string, message: string): string => {
  if (code === 'concurrency_cap') return say(brand).conversationCap
  if (code === 'artifact_chat_disabled') {
    return `Ask ${brand} is turned off for this artifact. Someone who can edit the artifact can turn it on in its settings, under “Ask ${brand}”.`
  }
  if (/^(artifact|companion)_/.test(code)) return ARTIFACT_START_FALLBACK
  if (code || message.includes('429')) return chatErrorCopy(brand, message, code)
  return ARTIFACT_START_FALLBACK
}

export const DATA_APP_START_FALLBACK =
  'Could not open a conversation about this data app — you may not have access to build it.'

export const dataAppStartMessage = (brand: string, code: string, message: string): string => {
  if (code === 'concurrency_cap') return say(brand).conversationCap
  if (code || message.includes('429')) return chatErrorCopy(brand, message, code)
  return DATA_APP_START_FALLBACK
}

export const ACTION_START_FALLBACK =
  'Could not open this action in chat. Prepare it again from the report.'

export const actionStartMessage = (
  brand: string,
  code: string,
  detail: { message: string; hint: string },
): string => {
  if (code === 'concurrency_cap') return say(brand).conversationCap
  if (detail.message) return detail.hint ? `${detail.message} (${detail.hint})` : detail.message
  return ACTION_START_FALLBACK
}

export const SESSION_EXPIRED_COPY = 'Your session expired — taking you to sign in…'
export const NO_CHAT_ACCESS_COPY =
  'You do not have access to chat — ask an administrator to grant it.'
export const AGENT_ACCESS_COPY =
  'You no longer have access to this agent, so it cannot answer here.'
export const PAUSED_PLACEHOLDER = 'This agent is paused'
export const OFFLINE_APPROVAL_COPY =
  'Not connected — reconnecting. Try the approval again in a moment.'
export const OFFLINE_ANSWER_COPY = 'Not connected — reconnecting. Try answering again in a moment.'
export const HISTORY_RETRY_WAIT = 'Earlier messages will load when this answer finishes.'

export const RESTORE_COPY = {
  deniedNote:
    'You do not have access to that conversation. Nothing was lost from it — ask an administrator to grant you chat access, then open it again. This is a new chat in the meantime.',
  deniedToast: 'You do not have access to that conversation.',
  embeddedToast:
    "That conversation isn't available to you, so this is your conversation with the agent instead.",
  failedNote:
    'That conversation could not be opened — it may have been deleted, or it belongs to someone else. Nothing was lost from it; this is a new chat.',
  failedStatus: 'Conversation could not be opened.',
  failedToast: 'That conversation could not be opened.',
  resumeNote:
    'Could not reconnect to this conversation just now. Nothing is lost — send a message or reload the page to try again.',
} as const

export const HISTORY_COPY = {
  failed: "Couldn't load the earlier messages in this conversation. Nothing is lost.",
  failedAgain: "Still couldn't load the earlier messages. Try again in a moment.",
  retryToast: "Still couldn't load the earlier messages.",
  older: 'Could not load earlier messages',
} as const

export const SEND_FAILURE_COPY = {
  notReady: (detail: string) => `Runner did not become ready: ${detail}`,
  droppedBeforeReady: 'WebSocket dropped before runner became ready.',
  droppedBeforeSend: 'WebSocket dropped before the message could be sent.',
} as const

export const withDetail = (text: string, detail: string) => (detail ? `${text} (${detail})` : text)

export const undeliveredCopy = (brand: string) => say(brand).undeliveredSubmit

export const forbiddenCopy = (brand: string, code: string): string => {
  if (code === 'view_as_read_only')
    return `You're viewing ${brand} as another user, and view-as is read-only. Exit view-as to do this as yourself.`
  if (code === 'agent_paused') return 'This agent is paused.'
  if (code === 'agent_owner_deactivated')
    return "This agent is paused: its owner's account is deactivated."
  return NO_CHAT_ACCESS_COPY
}

export const refusalCopy = (
  brand: string,
  status: number,
  code: string,
  message: string,
): { text: string; tone: NoticeTone } => {
  const words = say(brand)
  const unreachable = `${brand} couldn't be reached just now.`
  const pick = (): string => {
    if (status === 429) {
      if (code === 'concurrency_cap') return words.conversationCap
      if (code === 'run_budget_exhausted') return words.runBudget
      if (/budget/.test(code)) return words.monthlyBudget
      if (/rate_limit/.test(code)) return words.senderThrottle
      return words.upstreamRateLimit
    }
    if (status === 403)
      return code === 'view_as_read_only'
        ? forbiddenCopy(brand, code)
        : "You don't have access to do that."
    if (status >= 500) return `${brand} couldn't process that. Try again in a moment.`
    return message.includes(' ') && status !== 0 && !/^\d{3}\b/.test(message)
      ? message
      : unreachable
  }
  const cause = pick()
  return {
    text: `${cause} Your question is back in the box.`,
    tone: cause === unreachable ? 'error' : chatErrorTone(message, code),
  }
}

export const requestErrorCopy = (
  brand: string,
  error: unknown,
  fallback: string,
): { text: string; tone: NoticeTone } => {
  const status = error instanceof ApiError ? error.status : 0
  const detail = error instanceof ApiError ? error.detail : undefined
  const body = isRecord(detail) ? detail : null
  const code = String(body?.kind ?? body?.code ?? '')
  const said = String(body?.hint ?? body?.message ?? (typeof detail === 'string' ? detail : ''))
  const words = say(brand)
  const text = (() => {
    if (status === 429) {
      if (code === 'concurrency_cap') return words.conversationCap
      if (code === 'run_budget_exhausted') return words.runBudget
      if (/budget/i.test(code)) return words.monthlyBudget
      if (code === 'rate_limit') return words.senderThrottle
      return words.upstreamRateLimit
    }
    if (status === 403)
      return code === 'view_as_read_only'
        ? forbiddenCopy(brand, code)
        : "You don't have access to do that."
    if (status >= 500) return `${brand} couldn't process that. Try again in a moment.`
    return said.includes(' ') ? said : fallback
  })()
  return { text, tone: chatErrorTone(said || text, code || String(status)) }
}
