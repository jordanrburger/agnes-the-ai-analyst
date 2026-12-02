import { STOCK_GREETING, type Surfaces, type WorkingCopy } from '../agent-settings/model'
import { pluralWord } from '../../patterns/pluralize'

export const MAX_MSG_CHARS = 20000
export const MAX_HISTORY = 40
export const HAND_EDIT_RELAY_MAX = 2000

export const PATCH_KEYS = [
  'name',
  'role',
  'instructions',
  'tone',
  'greeting',
  'knowledge',
  'plugins',
  'surfaces',
] as const
export type PatchKey = (typeof PATCH_KEYS)[number]
export type PatchFields = Pick<WorkingCopy, PatchKey>
export type AgentPatch = Partial<PatchFields>

export const OFFERABLE: readonly PatchKey[] = [
  'name',
  'role',
  'instructions',
  'greeting',
  'tone',
  'knowledge',
  'plugins',
]

export const FIELD_WORDS: Record<PatchKey, string> = {
  name: 'the name',
  role: 'the role',
  instructions: 'the instructions',
  greeting: 'the greeting',
  tone: 'the tone',
  knowledge: 'the data & resources',
  plugins: 'the capabilities',
  surfaces: 'surfaces',
}

export const FIELD_LABEL: Partial<Record<PatchKey, string>> = {
  name: 'Name',
  role: 'Role',
  greeting: 'Greeting',
  tone: 'Tone',
  knowledge: 'Data & resources',
  plugins: 'Capabilities',
}

export const DEFAULT_CHIPS = [
  'An agent for pipeline questions',
  'Something that answers HR policy questions',
  'A finance agent for margin and revenue',
]

export type Opening =
  | { kind: 'new' }
  | { kind: 'edit'; name: string }
  | { kind: 'brief'; sent: boolean }
  | { kind: 'template'; name: string }

export function openingMessage(opening: Opening): string {
  switch (opening.kind) {
    case 'edit':
      return `What should change${opening.name ? ` in ${opening.name}` : ''}? Tell me in your own words, like “also cover refunds” or “keep the answers shorter,” and I will update the setup on the right.`
    case 'brief':
      return opening.sent
        ? 'I’ll draft this agent from your description and fill in the setup on the right. Then tell me what to change.'
        : 'Your description is in the box below. Press send to let Agnes draft it.'
    case 'template':
      return `Starting from ${opening.name || 'the template'}. Tell me what to change, or save it as it is.`
    case 'new':
      return 'Hi! I will help you build an agent. You can say something like, “an agent that answers pipeline questions for the sales team” or “something that looks up policies from the handbook.”\n\nWhat would you like it to do?'
  }
}

const joinWords = (words: string[]): string =>
  words.length < 2 ? (words[0] ?? '') : `${words.slice(0, -1).join(', ')} and ${words.at(-1)}`

export const fieldWords = (keys: readonly PatchKey[]): string =>
  joinWords(keys.map((key) => FIELD_WORDS[key]))

export function keptNote(kept: readonly PatchKey[]): string {
  if (kept.length === 0) return ''
  return `Left ${fieldWords(kept)} as you had ${kept.length > 1 ? 'them' : 'it'}.`
}

export function visibleStream(text: string): string {
  let out = text
  const cut = out.search(/```(builder_patch|next_actions)/i)
  if (cut >= 0) out = out.slice(0, cut)
  const lastFence = out.lastIndexOf('```')
  if (lastFence >= 0 && (out.split('```').length - 1) % 2 === 1) out = out.slice(0, lastFence)
  return out
}

const PROTOCOL_FENCES = ['builder_patch', 'next_actions', 'sources']

export function readerProse(text: string): string {
  let out = text
  for (const fence of PROTOCOL_FENCES) {
    out = out.replace(new RegExp(`\`\`\`${fence}[ \\t]*\\r?\\n[\\s\\S]*?\\r?\\n?\`\`\``, 'gi'), '')
    out = out.replace(new RegExp(`\`\`\`${fence}[ \\t]*\\r?\\n[\\s\\S]*$`, 'i'), '')
  }
  return out.trim()
}

export const ATTACHED_MARK = '\n\n(Attached material'
export const HAND_EDIT_NOTE = 'Edited by hand since your last reply'
export const RESUMED_NOTE = 'Picking this conversation up again; the configuration now holds'

export const OPENING_DIRECTIVE =
  '\n\n(Builder: this is the owner describing the agent you are configuring — the one in Session context, not any other. Call agent_builder_propose with everything you can infer BEFORE you reply, then say in two sentences what you set and what is still open. Never answer with where to click.)'

export function ownWords(text: string): string {
  const cuts = ['\n\n(Builder:', `\n\n(${HAND_EDIT_NOTE}`, `\n\n(${RESUMED_NOTE}`, ATTACHED_MARK]
    .map((mark) => text.indexOf(mark))
    .filter((index) => index !== -1)
  return (cuts.length ? text.slice(0, Math.min(...cuts)) : text).trim()
}

export function clipMsg(text: string): string {
  const points = Array.from(text)
  return points.length > MAX_MSG_CHARS ? points.slice(0, MAX_MSG_CHARS).join('') : text
}

export const trimHistory = <T>(rows: readonly T[]): T[] =>
  rows.length > MAX_HISTORY ? rows.slice(-MAX_HISTORY) : [...rows]

export const sameValue = (x: unknown, y: unknown): boolean =>
  JSON.stringify(x ?? null) === JSON.stringify(y ?? null)

export function patchFields(agent: PatchFields): PatchFields {
  return {
    name: agent.name,
    role: agent.role,
    instructions: agent.instructions,
    tone: agent.tone,
    greeting: agent.greeting,
    knowledge: [...agent.knowledge],
    plugins: [...agent.plugins],
    surfaces: { ...agent.surfaces },
  }
}

function setField<K extends PatchKey>(target: AgentPatch, key: K, value: AgentPatch[K]) {
  target[key] = value
}

const relayText = (value: unknown): string =>
  typeof value === 'string' ? value : JSON.stringify(value ?? null)

export interface HandEditRelay {
  note: string
  held: PatchKey[]
}

export function handEditNote(
  now: PatchFields,
  lastSent: PatchFields | null,
  resumed: boolean,
): HandEditRelay {
  if (!lastSent && !resumed) return { note: '', held: [] }
  const changed: string[] = []
  const held: PatchKey[] = []
  for (const key of PATCH_KEYS) {
    if (lastSent && sameValue(now[key], lastSent[key])) continue
    const value = relayText(now[key])
    if (value.length > HAND_EDIT_RELAY_MAX) {
      held.push(key)
      changed.push(
        `${key} → (edited by hand; too long to relay here, so it stays exactly as the owner wrote it — do not propose it)`,
      )
    } else changed.push(`${key} → "${value}"`)
  }
  const lead = lastSent ? HAND_EDIT_NOTE : RESUMED_NOTE
  return { note: changed.length ? `\n\n(${lead}: ${changed.join('; ')})` : '', held }
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

export function parsePatch(raw: unknown): AgentPatch {
  if (!isRecord(raw)) return {}
  const out: AgentPatch = {}
  for (const key of ['name', 'role', 'instructions', 'tone', 'greeting'] as const) {
    const value = raw[key]
    if (typeof value === 'string') out[key] = value
  }
  for (const key of ['knowledge', 'plugins'] as const) {
    const value = raw[key]
    if (Array.isArray(value))
      out[key] = value.filter((item): item is string => typeof item === 'string')
  }
  const surfaces = raw.surfaces
  if (isRecord(surfaces)) {
    const flags: Surfaces = {}
    for (const [surface, on] of Object.entries(surfaces)) flags[surface] = on === true
    out.surfaces = flags
  }
  return out
}

export function ownerHas(key: PatchKey, value: unknown): boolean {
  if (Array.isArray(value)) return value.length > 0
  if (typeof value !== 'string') return false
  const text = value.trim()
  if (!text) return false
  if (key === 'name') return text.toLowerCase() !== 'untitled'
  if (key === 'tone') return text !== 'concise'
  if (key === 'greeting') return text !== STOCK_GREETING
  return true
}

export interface MergeInput {
  current: PatchFields
  patch: AgentPatch
  sent: PatchFields
  bound: boolean
  focused: PatchKey | null
  held: ReadonlySet<PatchKey>
  file: string | null
  origin: PatchFields | null
}

export interface MergeResult {
  writes: AgentPatch
  sent: PatchFields
  kept: PatchKey[]
  before: AgentPatch
  offered: AgentPatch
  released: PatchKey[]
}

export function mergePatch({
  current,
  patch,
  sent,
  bound,
  focused,
  held,
  file,
  origin,
}: MergeInput): MergeResult {
  const writes: AgentPatch = {}
  const before: AgentPatch = {}
  const offered: AgentPatch = {}
  const kept: PatchKey[] = []
  const released: PatchKey[] = []
  const nextSent: PatchFields = { ...sent }
  for (const key of PATCH_KEYS) {
    let proposed = patch[key]
    if (proposed === undefined) continue
    if (held.has(key)) {
      kept.push(key)
      released.push(key)
      continue
    }
    if (key === 'instructions' && bound) continue
    if (focused === key || !sameValue(current[key], sent[key])) {
      kept.push(key)
      continue
    }
    if (file && key === 'surfaces' && isRecord(proposed)) {
      const added: Surfaces = { ...current.surfaces }
      for (const [surface, on] of Object.entries(proposed)) if (on === true) added[surface] = true
      proposed = added
    }
    if (file && sameValue(current[key], proposed)) continue
    if (
      file &&
      OFFERABLE.includes(key) &&
      origin &&
      ownerHas(key, origin[key]) &&
      !sameValue(current[key], proposed)
    ) {
      if (!ownerHas(key, proposed) && key !== 'tone') {
        kept.push(key)
        continue
      }
      setField(offered, key, proposed)
      continue
    }
    if (file) setField(before, key, current[key])
    setField(writes, key, proposed)
    setField(nextSent, key, proposed)
  }
  return { writes, sent: nextSent, kept, before, offered, released }
}

export interface UndoRecord {
  seq: number
  file: string | null
  names: PatchKey[]
  fields: AgentPatch
  after: AgentPatch
  offer: OfferRecord | null
}

export interface OfferRecord {
  seq: number
  file: string | null
  names: PatchKey[]
  fields: AgentPatch
  base: AgentPatch
  dismissed: boolean
  viaUndo: boolean
}

export interface TurnCard {
  undo: UndoRecord | null
  offer: OfferRecord | null
  note: string | null
  diffOpen: boolean
  peekOpen: boolean
}

export const EMPTY_CARD: TurnCard = {
  undo: null,
  offer: null,
  note: null,
  diffOpen: false,
  peekOpen: false,
}

const keysOf = (patch: AgentPatch): PatchKey[] =>
  PATCH_KEYS.filter((key) => patch[key] !== undefined)

export function recordFileTurn(
  card: TurnCard,
  seq: number,
  file: string,
  current: PatchFields,
  before: AgentPatch,
  offered: AgentPatch,
): TurnCard {
  let next = card
  const wrote = keysOf(before)
  if (wrote.length) {
    let undo =
      next.undo && next.undo.seq === seq && !next.undo.offer
        ? next.undo
        : { seq, file, names: [], fields: {}, after: {}, offer: null }
    if (undo !== next.undo) next = { ...next, diffOpen: false }
    undo = { ...undo, names: [...undo.names], fields: { ...undo.fields }, after: { ...undo.after } }
    for (const key of wrote) {
      if (!undo.names.includes(key)) {
        undo.names.push(key)
        setField(undo.fields, key, before[key])
      }
      setField(undo.after, key, current[key])
    }
    next = { ...next, undo }
  }
  const asked = keysOf(offered)
  if (asked.length) {
    let offer = next.offer
    if (!offer || offer.seq !== seq) {
      if (offer?.file)
        next = { ...next, note: `The proposal from ${offer.file} was replaced by this one.` }
      offer = { seq, file, names: [], fields: {}, base: {}, dismissed: false, viaUndo: false }
      next = { ...next, peekOpen: false }
    }
    offer = {
      ...offer,
      names: [...offer.names],
      fields: { ...offer.fields },
      base: { ...offer.base },
    }
    for (const key of asked) {
      if (!offer.names.includes(key)) offer.names.push(key)
      setField(offer.fields, key, offered[key])
      setField(offer.base, key, current[key])
    }
    next = { ...next, offer }
  }
  return next
}

export function settleTurnCard(card: TurnCard, current: PatchFields): TurnCard {
  let next = card
  const undo = next.undo
  if (undo && undo.names.some((key) => !sameValue(current[key], undo.after[key])))
    next = { ...next, undo: null }
  const offer = next.offer
  if (offer && offer.names.some((key) => !sameValue(current[key], offer.base[key])))
    next = {
      ...next,
      offer: null,
      note: `Withdrew the proposal for ${fieldWords(offer.names)}: ${offer.names.length > 1 ? 'those fields have' : 'that field has'} changed since it was made.`,
    }
  return next
}

export function retirePreviousUndo(card: TurnCard, seq: number): TurnCard {
  return card.undo && card.undo.seq !== seq ? { ...card, undo: null, diffOpen: false } : card
}

export function fileTurnChangedNothing(
  card: TurnCard,
  seq: number,
  file: string,
  kept: readonly PatchKey[],
): TurnCard {
  if (kept.length) return card
  const wrote = card.undo?.seq === seq
  const asked = card.offer?.seq === seq
  if (wrote || asked) return card
  const line = `Nothing in the configuration changed from ${file}. Tell the builder what to take from it, or edit the configuration by hand.`
  return { ...card, note: card.note ? `${card.note} ${line}` : line }
}

export type CardAct = 'diff' | 'peek' | 'undo' | 'drop' | 'show' | 'take' | 'keep'

export interface CardOutcome {
  card: TurnCard
  writes: AgentPatch | null
}

export function actOnTurnCard(card: TurnCard, act: CardAct, current: PatchFields): CardOutcome {
  const settled = settleTurnCard(card, current)
  if (act === 'diff') return { card: { ...settled, diffOpen: !settled.diffOpen }, writes: null }
  if (act === 'peek') return { card: { ...settled, peekOpen: !settled.peekOpen }, writes: null }
  const { undo, offer } = settled
  if (act === 'undo' && undo) {
    const writes: AgentPatch = {}
    for (const key of undo.names) setField(writes, key, undo.fields[key])
    const after = { ...current, ...writes }
    const handed: OfferRecord | null = undo.offer
      ? {
          ...undo.offer,
          dismissed: true,
          viaUndo: true,
          base: Object.fromEntries(undo.offer.names.map((key) => [key, after[key]])),
        }
      : null
    return {
      card: {
        ...settled,
        undo: null,
        offer: handed ?? settled.offer,
        note: undo.offer ? null : `Put ${fieldWords(undo.names)} back.`,
      },
      writes,
    }
  }
  if (act === 'drop' && offer)
    return {
      card: {
        ...settled,
        offer: null,
        note: `Discarded the version from ${offer.file || 'the file'}.`,
      },
      writes: null,
    }
  if (act === 'show' && offer)
    return {
      card: { ...settled, offer: { ...offer, dismissed: false, viaUndo: false }, note: null },
      writes: null,
    }
  if (act === 'take' && offer) {
    const writes: AgentPatch = {}
    const prev: AgentPatch = {}
    for (const key of offer.names) {
      setField(writes, key, offer.fields[key])
      setField(prev, key, current[key])
    }
    return {
      card: {
        ...settled,
        undo: {
          seq: offer.seq,
          file: offer.file,
          names: [...offer.names],
          fields: prev,
          after: { ...writes },
          offer,
        },
        diffOpen: false,
        offer: null,
        note: null,
      },
      writes,
    }
  }
  if (act === 'keep' && offer)
    return { card: { ...settled, offer: { ...offer, dismissed: true }, note: null }, writes: null }
  return { card: settled, writes: null }
}

export type DiffRow = { kind: 'same' | 'del' | 'add'; text: string }

export interface LineDiff {
  rows: DiffRow[]
  added: number
  removed: number
}

export function lineDiff(before: string, after: string): LineDiff | null {
  const x = before ? before.split('\n') : []
  const y = after ? after.split('\n') : []
  const n = x.length
  const m = y.length
  if (n * m > 400000) return null
  const width = m + 1
  const lcs = new Int32Array((n + 1) * width)
  const at = (i: number, j: number) => lcs[i * width + j] ?? 0
  const line = (lines: string[], index: number) => lines[index] ?? ''
  for (let i = n - 1; i >= 0; i--)
    for (let j = m - 1; j >= 0; j--)
      lcs[i * width + j] =
        line(x, i) === line(y, j) ? at(i + 1, j + 1) + 1 : Math.max(at(i + 1, j), at(i, j + 1))
  const rows: DiffRow[] = []
  let added = 0
  let removed = 0
  let i = 0
  let j = 0
  while (i < n && j < m) {
    if (line(x, i) === line(y, j)) {
      rows.push({ kind: 'same', text: line(x, i) })
      i++
      j++
    } else if (at(i + 1, j) >= at(i, j + 1)) {
      rows.push({ kind: 'del', text: line(x, i) })
      removed++
      i++
    } else {
      rows.push({ kind: 'add', text: line(y, j) })
      added++
      j++
    }
  }
  for (; i < n; i++, removed++) rows.push({ kind: 'del', text: line(x, i) })
  for (; j < m; j++, added++) rows.push({ kind: 'add', text: line(y, j) })
  return { rows, added, removed }
}

export function diffShape(diff: LineDiff | null): string {
  if (!diff || (!diff.added && !diff.removed)) return ''
  const bits = [diff.removed ? `−${diff.removed}` : '', diff.added ? `+${diff.added}` : ''].filter(
    Boolean,
  )
  return `${bits.join(' ')} ${pluralWord(diff.removed + diff.added, 'line')}`
}

export type DiffLine = { kind: DiffRow['kind'] | 'gap'; text: string }

export function diffLines(diff: LineDiff): DiffLine[] {
  const keep = new Set<number>()
  diff.rows.forEach((row, index) => {
    if (row.kind === 'same') return
    for (let k = index - 2; k <= index + 2; k++) keep.add(k)
  })
  const out: DiffLine[] = []
  let gap = false
  diff.rows.forEach((row, index) => {
    if (row.kind === 'same' && !keep.has(index)) {
      gap = true
      return
    }
    if (gap) {
      out.push({ kind: 'gap', text: '⋯' })
      gap = false
    }
    const sign = row.kind === 'del' ? '−' : row.kind === 'add' ? '+' : ' '
    out.push({ kind: row.kind, text: `${sign} ${row.text}` })
  })
  return out
}

export function shortValue(
  value: unknown,
  key: PatchKey,
  nameOf: (key: PatchKey, id: string) => string,
): string {
  if (Array.isArray(value)) {
    if (!value.length) return '(none)'
    const names = value.slice(0, 3).map((id) => nameOf(key, String(id)))
    return names.join(', ') + (value.length > 3 ? ` +${value.length - 3} more` : '')
  }
  const text = String(value ?? '')
    .replace(/\s+/g, ' ')
    .trim()
  return text.length > 120 ? `${text.slice(0, 119)}…` : text || '(empty)'
}
