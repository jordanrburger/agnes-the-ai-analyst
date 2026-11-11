import type { Draft } from './model'
import { MAX_MD_BYTES, listWords } from './model'
import { pluralize, pluralWord } from '../../patterns/pluralize'
import { formatBytes, formatNumber } from '../../patterns/numberFormat'

export const MAX_MSG_CHARS = 20000
export const MAX_HISTORY = 40
export const MAX_ATTACH_CHARS = 20000
export const MAX_CHAT_FILE_BYTES = MAX_MD_BYTES
export const OFFER_INLINE_LINES = 8
export const TURN_TIMEOUT_MS = 60000

export const CHAT_FILE_EXT_RE = /\.(md|markdown|mdx|txt|text|log|sql|csv|tsv|json|yaml|yml)$/i
export const CHAT_FILE_KINDS = 'Markdown, plain text, logs, SQL, CSV, TSV, JSON or YAML'
const DOC_EXT_RE = /\.(pdf|docx?|pptx?|xlsx?|odt|odp|ods|rtf|epub|pages|key|numbers)$/i
const IMG_EXT_RE = /\.(png|jpe?g|gif|webp|svg|heic|tiff?|bmp)$/i

export type PatchField = 'name' | 'description' | 'category' | 'body'
export const PATCH_FIELDS: readonly PatchField[] = ['name', 'description', 'category', 'body']

export interface Row {
  role: 'user' | 'assistant'
  text: string
  note?: string | null
  page?: boolean
}

export interface ChatFile {
  name: string
  text: string
  totalChars: number
  truncated: boolean
}

export interface Offer {
  fields: Partial<Record<PatchField, string>>
  names: PatchField[]
  file: string | null
  dismissed?: boolean
  viaUndo?: boolean
}

export interface Undo {
  fields: Partial<Record<PatchField, string>>
  names: PatchField[]
  file: string | null
  offer: Offer | null
}

const FIELD_WORDS: Record<PatchField, string> = {
  name: 'the name',
  description: 'the description',
  category: 'the category',
  body: 'the instructions',
}

export const fieldWords = (keys: readonly PatchField[]) =>
  listWords(keys.map((k) => FIELD_WORDS[k]))

export function patchNote(applied: readonly PatchField[], kept: readonly PatchField[]): string {
  if (!applied.length && !kept.length) return 'Nothing changed in the panel.'
  const parts: string[] = []
  if (applied.length) parts.push(`Wrote ${fieldWords(applied)}.`)
  if (kept.length)
    parts.push(`Left ${fieldWords(kept)} as you had ${kept.length > 1 ? 'them' : 'it'}.`)
  return parts.join(' ')
}

export const clipMsg = (text: string) => {
  const points = Array.from(text)
  return points.length > MAX_MSG_CHARS ? points.slice(0, MAX_MSG_CHARS).join('') : text
}

export const trimHistory = <T>(rows: readonly T[]): T[] =>
  rows.length > MAX_HISTORY ? rows.slice(-MAX_HISTORY) : [...rows]

export function refusalFor(file: File): string {
  const ext = /\.([a-z0-9]+)$/i.exec(file.name)?.[1]?.toLowerCase() ?? ''
  if (DOC_EXT_RE.test(file.name) || /^application\/(pdf|msword|vnd\.)/.test(file.type))
    return `I cannot read ${ext ? `.${ext} files` : 'that format'} yet — only text. Copy the part that matters and paste it into the message, or save the file as .md.`
  if (IMG_EXT_RE.test(file.name) || file.type.startsWith('image/'))
    return 'I cannot read images yet, only text. If the picture is of a document, paste its words into the message instead.'
  return `I can only read text files here — ${CHAT_FILE_KINDS}. If yours is text under another name, rename it to .txt and try again.`
}

export function readable(file: File): string | null {
  if (!CHAT_FILE_EXT_RE.test(file.name) && !file.type.startsWith('text/')) return refusalFor(file)
  if (file.size > MAX_CHAT_FILE_BYTES)
    return `That file is ${formatBytes(file.size)}, over the ${formatBytes(MAX_CHAT_FILE_BYTES)} this takes. Only the first ${formatNumber(MAX_ATTACH_CHARS)} characters of a file are read anyway — paste the part that matters instead.`
  return null
}

export function chatFileFrom(name: string, text: string): ChatFile | string {
  if (!text.trim()) return 'That file read as empty.'
  const bad = (text.match(/�/g) ?? []).length
  if (bad > 8 && bad / text.length > 0.02)
    return 'That file is not UTF-8 text — it reads as garbled characters. Re-save it as UTF-8, or paste the part that matters.'
  const truncated = text.length > MAX_ATTACH_CHARS
  return {
    name,
    text: truncated ? text.slice(0, MAX_ATTACH_CHARS) : text,
    totalChars: text.length,
    truncated,
  }
}

export function attachMeta(file: ChatFile): string {
  const words = file.text.split(/\s+/).filter(Boolean).length
  if (!file.truncated) return `${formatNumber(words)} ${pluralWord(words, 'word')}`
  return `first ${formatNumber(MAX_ATTACH_CHARS)} of ${formatNumber(file.totalChars)} characters`
}

export const attachTranscriptLine = (file: ChatFile) =>
  `[Attached ${file.name} · ${attachMeta(file)}]`

export function splitFrontmatter(text: string): [string, string] {
  const match = /^---\r?\n([\s\S]*?)\r?\n---\r?\n?/.exec(text)
  if (!match) return ['', text]
  return [match[0], text.slice(match[0].length).replace(/^\r?\n/, '')]
}

export const sizeOf = (text: string) => {
  const lines = text.split(/\n/).length
  return pluralize(lines, 'line')
}

export interface Merge {
  draft: Draft
  applied: PatchField[]
  kept: PatchField[]
  offered: Offer['fields']
  offeredNames: PatchField[]
  before: Undo['fields']
}

export function mergePatch(
  current: Draft,
  sent: Draft,
  patch: Partial<Record<PatchField, string>>,
  focused: PatchField | null,
  withFile: boolean,
): Merge {
  const draft = { ...current }
  const merge: Merge = { draft, applied: [], kept: [], offered: {}, offeredNames: [], before: {} }
  for (const key of PATCH_FIELDS) {
    const value = patch[key]
    if (value === undefined) continue
    if (focused === key || (current[key] ?? '') !== (sent[key] ?? '')) {
      merge.kept.push(key)
      continue
    }
    if (withFile && current[key].trim() && current[key] !== value) {
      if (!value.trim()) {
        merge.kept.push(key)
        continue
      }
      merge.offered[key] = value
      merge.offeredNames.push(key)
      continue
    }
    merge.before[key] = current[key]
    draft[key] = value
    merge.applied.push(key)
  }
  return merge
}

export type TurnFailureKind =
  | 'too_long'
  | 'llm_unavailable'
  | 'timeout'
  | 'stopped'
  | 'offline'
  | 'http'

export class TurnFailure extends Error {
  constructor(
    readonly kind: TurnFailureKind,
    message: string,
  ) {
    super(message)
    this.name = 'TurnFailure'
  }
}

const recordOf = (value: unknown): Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)
    ? Object.fromEntries(Object.entries(value))
    : {}

export function turnFailure(
  error: unknown,
  status: number | null,
  detail: unknown,
  how: { timedOut: boolean; stopped: boolean },
): TurnFailure {
  if (how.timedOut)
    return new TurnFailure(
      'timeout',
      `That turn took longer than ${Math.round(TURN_TIMEOUT_MS / 1000)} seconds and was given up on. Try again.`,
    )
  if (how.stopped) return new TurnFailure('stopped', 'Stopped. Nothing was changed.')
  if (status !== null) {
    if (status === 422 || Array.isArray(detail))
      return new TurnFailure(
        'too_long',
        'This conversation carries more text than one turn can send. Shorten your last message, or start a fresh one — the configuration keeps your work.',
      )
    const d = recordOf(detail)
    const hint = typeof d.hint === 'string' ? d.hint : ''
    const kind = typeof d.kind === 'string' ? d.kind : ''
    if (kind === 'builder_llm_unavailable')
      return new TurnFailure(
        'llm_unavailable',
        hint || 'No AI credential is configured on this instance.',
      )
    const message = typeof d.message === 'string' ? d.message : ''
    return new TurnFailure(
      'http',
      hint ||
        message ||
        `The assistant could not answer (the server said ${status}${kind ? `, ${kind}` : ''}). Your message is still here — try again, or fill the configuration on the right by hand.`,
    )
  }
  if (error instanceof TypeError)
    return new TurnFailure(
      'offline',
      'Could not reach the server. Nothing was sent, and your message is still here — try again.',
    )
  return new TurnFailure(
    'http',
    'Something went wrong reading the answer. Your message is still here — try again, or fill the configuration on the right by hand.',
  )
}

export function patchFrom(raw: Record<string, unknown> | null | undefined) {
  const patch: Partial<Record<PatchField, string>> = {}
  for (const key of PATCH_FIELDS) {
    const value = raw?.[key]
    if (typeof value === 'string') patch[key] = value
  }
  return patch
}

export function diffCounts(lines: readonly { kind: string }[] | null) {
  if (!lines) return null
  return {
    added: lines.filter((line) => line.kind === 'added').length,
    removed: lines.filter((line) => line.kind === 'removed').length,
  }
}

export function diffShape(counts: { added: number; removed: number } | null): string {
  if (!counts || (!counts.added && !counts.removed)) return ''
  const bits = []
  if (counts.removed) bits.push(`−${counts.removed}`)
  if (counts.added) bits.push(`+${counts.added}`)
  return `${bits.join(' ')} ${pluralWord(counts.added + counts.removed, 'line')}`
}

export const CHAT_FILE_ACCEPT =
  '.md,.markdown,.mdx,.txt,.text,.log,.sql,.csv,.tsv,.json,.yaml,.yml,text/plain,text/markdown,text/csv,application/json'

export function offerStakes(editing: boolean, label: string): string {
  return editing
    ? `Changes this draft. The published ${label.toLowerCase()} only changes when you Save changes.`
    : 'Changes the panel on the right. Nothing is published until you Save to Library.'
}
