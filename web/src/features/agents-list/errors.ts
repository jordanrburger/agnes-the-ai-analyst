export type ErrorCause =
  | 'ai_setup'
  | 'limit'
  | 'auth'
  | 'connection'
  | 'rejected'
  | 'unavailable'
  | 'other'

export interface PlainError {
  text: string
  raw: string
  cause: ErrorCause
}

const KNOWN: Record<string, { text: string; cause: ErrorCause }> = {
  kai_integration_not_configured: {
    text: "The AI service isn't set up on this workspace.",
    cause: 'ai_setup',
  },
  run_budget_exhausted: { text: 'It ran out of its spending limit for one run.', cause: 'limit' },
  budget_exhausted: { text: 'It used up its monthly token budget.', cause: 'limit' },
  wait_exhausted: { text: 'It waited too long for an answer and gave up.', cause: 'limit' },
}

const AUTH = /unauthori[sz]ed|forbidden|invalid[ _-]?token|\bcredentials?\b|\b40[13]\b/i
const UNREACHABLE =
  /couldn'?t reach|could not reach|not reachable|unreachable|connection (refused|reset|error|failed)|econnrefused|enotfound|getaddrinfo|network error|name resolution/i

function byStatus(status: number, ai: boolean): { text: string; cause: ErrorCause } {
  const who = ai ? 'The AI service' : 'A service it uses'
  if (status === 401 || status === 403)
    return {
      text: `${who} refused its access. A connection or key may need to be set up again.`,
      cause: 'auth',
    }
  if (status === 408 || status === 504)
    return {
      text: `${who} took too long to answer. Trying again usually helps.`,
      cause: 'unavailable',
    }
  if (status === 429)
    return {
      text: `${who} was busy and asked it to slow down. Trying again later usually helps.`,
      cause: 'unavailable',
    }
  if (status < 500) return { text: `${who} turned down its request.`, cause: 'rejected' }
  return { text: `${who} didn't answer. Trying again usually helps.`, cause: 'unavailable' }
}

const MACHINE_LEAD = /^([a-z][\w.-]*:\s*[^.]*\b[45]\d\d\b[^.]*\.)\s+(\S.+)$/is

const looksMachine = (m: string) =>
  /\b[a-z0-9]+_[a-z0-9_]+\b/.test(m) ||
  /^[a-z][\w .-]*:\s/i.test(m) ||
  /\b[A-Z]\w*(Error|Exception):/.test(m) ||
  /traceback|exception|\berror:/i.test(m) ||
  !/\s/.test(m)

const toYou = (text: string) =>
  text.replace(/\bthis user's\b/gi, 'your').replace(/\bthis user\b/gi, 'you')

export function plainError(
  message: string | null | undefined,
  code?: string | null,
): PlainError | null {
  const raw = (message ?? '').trim() || (code ?? '').trim()
  if (!raw) return null
  const known =
    (code ? KNOWN[code] : undefined) ??
    KNOWN[raw] ??
    Object.entries(KNOWN).find(([key]) => raw.includes(key))?.[1]
  if (known) return { ...known, raw }
  const explained = MACHINE_LEAD.exec(raw)
  if (explained && !looksMachine(explained[2]!))
    return {
      text: toYou(explained[2]!),
      cause: AUTH.test(explained[1]!) ? 'auth' : 'other',
      raw,
    }
  const status = /(?:^|:\s*|\bHTTP\s*|\bstatus(?: code)?\s*)([45]\d\d)\b/i.exec(raw)
  if (status) return { ...byStatus(Number(status[1]), /^engine\b/i.test(raw)), raw }
  if (AUTH.test(raw) && looksMachine(raw)) return { ...byStatus(401, /^engine\b/i.test(raw)), raw }
  if (UNREACHABLE.test(raw) && looksMachine(raw))
    return { text: "It couldn't reach a service it needs.", cause: 'connection', raw }
  if (!looksMachine(raw)) {
    const cause: ErrorCause = UNREACHABLE.test(raw)
      ? 'connection'
      : AUTH.test(raw)
        ? 'auth'
        : 'other'
    return { text: toYou(raw), cause, raw }
  }
  return {
    text: 'Something went wrong while it ran. Trying again usually helps.',
    cause: 'other',
    raw,
  }
}

export const fixesConnection = (error: PlainError | null) =>
  !error || error.cause === 'auth' || error.cause === 'connection'
