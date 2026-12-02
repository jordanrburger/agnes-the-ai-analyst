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
  run_budget_exhausted: { text: 'It hit its per-run budget.', cause: 'limit' },
  budget_exhausted: { text: 'It used up its monthly budget.', cause: 'limit' },
  wait_exhausted: { text: 'It gave up waiting for an answer.', cause: 'limit' },
  start_deadline_passed: {
    text: "It waited too long to start and didn't run.",
    cause: 'unavailable',
  },
}

const AUTH = /unauthori[sz]ed|forbidden|invalid[ _-]?token|\bcredentials?\b|\b40[13]\b/i
const UNREACHABLE =
  /couldn'?t reach|could not reach|not reachable|unreachable|connection (refused|reset|error|failed)|econnrefused|enotfound|getaddrinfo|network error|name resolution/i

function byStatus(status: number, ai: boolean): { text: string; cause: ErrorCause } {
  const who = ai ? 'The AI service' : 'A service it uses'
  if (status === 401 || status === 403)
    return {
      text: `${who} refused access. ${ai ? 'An admin needs to check its key.' : 'Sign in to it again.'}`,
      cause: 'auth',
    }
  if (status === 408 || status === 504)
    return { text: `${who} took too long to answer.`, cause: 'unavailable' }
  if (status === 429) return { text: `${who} was busy.`, cause: 'unavailable' }
  if (status < 500) return { text: `${who} rejected its request.`, cause: 'rejected' }
  return { text: `${who} didn't answer.`, cause: 'unavailable' }
}

const MACHINE_LEAD = /^([a-z][\w.-]*:\s*[^.]*\b[45]\d\d\b[^.]*\.)\s+(\S.+)$/is

const looksMachine = (m: string) =>
  /\b[a-z0-9]+_[a-z0-9_]+\b/.test(m) ||
  m.includes('__') ||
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
    text: 'Something went wrong while it ran.',
    cause: 'other',
    raw,
  }
}

export const fixesConnection = (error: PlainError | null) =>
  !error || error.cause === 'auth' || error.cause === 'connection'
