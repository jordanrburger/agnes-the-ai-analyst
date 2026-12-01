export const REVEAL_HINTS_PREFIX = 'agnes.agentRevealHints:'

const MAX_ENTRIES = 200

export interface ScheduleHint {
  next: string | null
  waiting: boolean
}

export interface ApprovalHint {
  effective: string
  override: string | null
  limit: string
}

export interface CardHint {
  kind: string
  source_id?: string | null
  href?: string | null
  oauth_setup_href?: string | null
  admin?: boolean | null
  attach?: boolean | null
  owner?: boolean | null
  redirect?: boolean | null
  paused?: boolean
}

interface Hints {
  schedules: Record<string, ScheduleHint>
  notes: Record<string, boolean>
  computers: Record<string, string | null>
  approval: Record<string, ApprovalHint>
  tails: Record<string, boolean>
  cards: Record<string, CardHint>
}

type Section = keyof Hints

let owner: string | null = null
let cache: { owner: string; hints: Hints } | null = null

const empty = (): Hints => ({
  schedules: {},
  notes: {},
  computers: {},
  approval: {},
  tails: {},
  cards: {},
})

const store = (): Storage | null => {
  try {
    return window.localStorage
  } catch {
    return null
  }
}

export const setRevealHintsOwner = (userId: string | null | undefined) => {
  owner = userId || null
  cache = null
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const load = (): Hints | null => {
  if (!owner) return null
  if (cache?.owner === owner) return cache.hints
  let hints = empty()
  try {
    const raw = store()?.getItem(REVEAL_HINTS_PREFIX + owner)
    const parsed: unknown = raw ? JSON.parse(raw) : null
    if (isRecord(parsed))
      for (const section of Object.keys(hints) as Section[])
        if (isRecord(parsed[section])) hints = { ...hints, [section]: parsed[section] }
  } catch {
    hints = empty()
  }
  cache = { owner, hints }
  return hints
}

const save = (hints: Hints) => {
  if (!owner) return
  try {
    store()?.setItem(REVEAL_HINTS_PREFIX + owner, JSON.stringify(hints))
  } catch {
    return
  }
}

function read<S extends Section>(section: S, key: string): Hints[S][string] | undefined {
  const hints = load()
  if (!hints || !Object.prototype.hasOwnProperty.call(hints[section], key)) return undefined
  return hints[section][key] as Hints[S][string]
}

function write<S extends Section>(section: S, entries: Record<string, Hints[S][string]>) {
  const hints = load()
  if (!hints) return
  const next = { ...hints[section] } as Record<string, Hints[S][string]>
  let changed = false
  for (const [key, value] of Object.entries(entries)) {
    if (JSON.stringify(next[key]) === JSON.stringify(value)) continue
    delete next[key]
    next[key] = value
    changed = true
  }
  if (!changed) return
  const keys = Object.keys(next)
  for (const key of keys.slice(0, Math.max(0, keys.length - MAX_ENTRIES))) delete next[key]
  const updated = { ...hints, [section]: next }
  if (cache) cache = { owner: cache.owner, hints: updated }
  save(updated)
}

function forget<S extends Section>(section: S, key: string) {
  const hints = load()
  if (!hints || !Object.prototype.hasOwnProperty.call(hints[section], key)) return
  const next = { ...hints[section] }
  delete next[key]
  const updated = { ...hints, [section]: next }
  if (cache) cache = { owner: cache.owner, hints: updated }
  save(updated)
}

export const scheduleHintFor = (agentId: string) => read('schedules', agentId)
export const rememberScheduleHints = (hints: Record<string, ScheduleHint>) =>
  write('schedules', hints)

export const noteHintFor = (agentId: string) => read('notes', agentId)
export const rememberNoteHint = (agentId: string, shown: boolean) =>
  write('notes', { [agentId]: shown })

export const computerHintFor = (agentId: string) => read('computers', agentId)
export const rememberComputerHint = (agentId: string, computerId: string | null) =>
  write('computers', { [agentId]: computerId })

export const approvalHintFor = (key: string) => read('approval', key)
export const rememberApprovalHint = (key: string, hint: ApprovalHint) =>
  write('approval', { [key]: hint })
export const forgetApprovalHint = (key: string) => forget('approval', key)

export const tailHintFor = (sessionId: string) => read('tails', sessionId)
export const rememberTailHint = (sessionId: string, runAtEnd: boolean) =>
  write('tails', { [sessionId]: runAtEnd })

const cardKey = (sessionId: string, ref: string) => `${sessionId}|${ref}`
export const cardHintFor = (sessionId: string, ref: string) =>
  read('cards', cardKey(sessionId, ref))
export const rememberCardHint = (sessionId: string, ref: string, hint: CardHint) =>
  write('cards', { [cardKey(sessionId, ref)]: hint })
