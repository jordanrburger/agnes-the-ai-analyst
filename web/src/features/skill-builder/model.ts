import { TYPES, type BuilderType } from './types'

export const NAME_RE = /^[a-z][a-z0-9-]{0,63}$/
export const MAX_BUNDLE_BYTES = 10 * 1024 * 1024
export const MAX_COMPONENTS = 25
export const MAX_MD_BYTES = 512 * 1024
export const MD_EXT_RE = /\.(md|markdown|mdx|txt)$/i
export const PREVIEW_LINES = 14

export interface ComponentRef {
  id: string
  type: string
  name: string
  title: string
  description: string
}

export interface ShareGroup {
  id: string
  name: string
}

export interface SourceFile {
  name: string
  size: number
  edited?: boolean
}

export type Access = 'private' | 'everyone'
export type BodyMode = 'write' | 'upload'
export type PluginSource = 'library' | 'upload'

export interface Draft {
  name: string
  description: string
  what_it_does: string
  try_asking: string
  category: string
  body: string
  access: Access
  share_groups: ShareGroup[]
  source_mode: BodyMode
  source_file: SourceFile | null
  pending_file_name: string | null
  drafted_from: string | null
  plugin_source: PluginSource
  components: ComponentRef[]
  saved_at?: string
}

export interface Floors {
  minDescription: number
  minBody: number
}

export const DEFAULT_FLOORS: Floors = { minDescription: 60, minBody: 200 }

export function makeDraft(): Draft {
  return {
    name: '',
    description: '',
    what_it_does: '',
    try_asking: '',
    category: '',
    body: '',
    access: 'private',
    share_groups: [],
    source_mode: 'write',
    source_file: null,
    pending_file_name: null,
    drafted_from: null,
    plugin_source: 'library',
    components: [],
  }
}

export interface Subject {
  type: BuilderType
  draft: Draft
  floors: Floors
  bundle: File | null
}

const trimmed = (value: string | null | undefined) => (value ?? '').trim()

export function isBlank({ draft, bundle }: Pick<Subject, 'draft' | 'bundle'>): boolean {
  return (
    !trimmed(draft.name) &&
    !trimmed(draft.description) &&
    !trimmed(draft.body) &&
    !draft.category &&
    !bundle &&
    !trimmed(draft.what_it_does) &&
    !trimmed(draft.try_asking) &&
    draft.components.length === 0
  )
}

export interface NameState {
  ok: boolean
  message: string
  error: boolean
}

export function nameState(type: BuilderType, name: string, faulted: boolean): NameState {
  const value = name.trim()
  if (!value)
    return {
      ok: false,
      error: false,
      message: `Lowercase letters, numbers and hyphens — e.g. ${TYPES[type].nameExample}.`,
    }
  if (!NAME_RE.test(value))
    return {
      ok: false,
      error: true,
      message: 'Must start with a letter and use only lowercase letters, numbers and hyphens.',
    }
  if (faulted) return { ok: true, error: false, message: '' }
  return {
    ok: true,
    error: false,
    message: 'Shape looks right — availability is checked when you save.',
  }
}

const hasContent = ({ type, draft, floors, bundle }: Subject) => {
  if (TYPES[type].source === 'bundle')
    return draft.plugin_source === 'upload' ? bundle !== null : draft.components.length > 0
  return trimmed(draft.body).length >= floors.minBody
}

export function canPublish(subject: Subject): boolean {
  const { type, draft, floors } = subject
  if (!nameState(type, draft.name, false).ok) return false
  if (trimmed(draft.description).length < floors.minDescription) return false
  return hasContent(subject)
}

export function listWords(words: readonly string[]): string {
  if (words.length < 2) return words[0] ?? ''
  return `${words.slice(0, -1).join(', ')} and ${words[words.length - 1]}`
}

export function publishBlocker(subject: Subject): string {
  const { type, draft, floors, bundle } = subject
  const want: string[] = []
  const description = trimmed(draft.description).length
  if (description < floors.minDescription)
    want.push(
      description
        ? `${floors.minDescription} characters of the description (you have ${description})`
        : 'a description',
    )
  if (TYPES[type].source === 'bundle') {
    const upload = draft.plugin_source === 'upload'
    if (upload ? !bundle : draft.components.length === 0)
      want.push(upload ? 'a .zip to upload' : 'at least one item from your Library')
  } else {
    const body = trimmed(draft.body).length
    const what = type === 'agent' ? 'the role definition' : 'the instructions'
    if (!body) want.push(what)
    else if (body < floors.minBody)
      want.push(`${floors.minBody} characters of ${what} (you have ${body})`)
  }
  if (!nameState(type, draft.name, false).ok) want.push('a name')
  return listWords(want)
}

export function fmtSize(bytes: number): string {
  const n = (value: number) => value.toFixed(1).replace(/\.0$/, '')
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${n(bytes / 1024)} KB`
  return `${n(bytes / (1024 * 1024))} MB`
}

const plural = (count: number, word: string) => `${count} ${word}${count === 1 ? '' : 's'}`

export function bodyStats({ type, draft, bundle }: Omit<Subject, 'floors'>): string {
  if (TYPES[type].source === 'bundle') {
    if (draft.plugin_source === 'library') {
      const count = draft.components.length
      return count ? plural(count, 'item') : 'none yet'
    }
    return bundle ? fmtSize(bundle.size) : 'no bundle yet'
  }
  const text = trimmed(draft.body)
  if (!text) return '—'
  const words = text.split(/\s+/).filter(Boolean).length
  const lines = text.split(/\n/).length
  return `${plural(words, 'word')} · ${plural(lines, 'line')}`
}

export function bodyCount(draft: Draft, floors: Floors): string {
  const count = trimmed(draft.body).length
  const from = draft.drafted_from ? ` Drafted from ${draft.drafted_from}.` : ''
  if (!count)
    return `Needs at least ${floors.minBody} characters — shorter than this is refused at save.`
  if (count < floors.minBody)
    return `${count} of at least ${floors.minBody} characters — shorter than this is refused at save.${from}`
  return `${count} characters.${from}`
}

export function descriptionCount(draft: Draft, floors: Floors): string {
  const count = trimmed(draft.description).length
  if (!count)
    return `Needs about ${floors.minDescription} characters — one sentence that says when to reach for it.`
  if (count < floors.minDescription)
    return `${count} of about ${floors.minDescription} characters — shorter than this gets refused at save.`
  return `${count} characters.`
}

export type AccessTier = 'private' | 'groups' | 'everyone'

export function accessTier(draft: Draft): AccessTier {
  if (draft.access === 'everyone') return 'everyone'
  return draft.share_groups.length ? 'groups' : 'private'
}

export function accessSummary(draft: Draft): string {
  const tier = accessTier(draft)
  if (tier === 'everyone') return 'Everyone'
  if (tier === 'groups') return plural(draft.share_groups.length, 'group')
  return 'Only you'
}

export function invocationName(name: string, owner: string): string {
  const value = name.trim()
  if (!value) return ''
  return owner ? `${value}-by-${owner}` : value
}

export function publisherKind(access: Access, isAdmin: boolean): 'user' | 'organization' {
  return access === 'everyone' && isAdmin ? 'organization' : 'user'
}

interface SlotRule {
  key: string
  label: string
  any: readonly (readonly [keyof Draft, number])[]
  optional?: boolean
}

const SLOT_RULES: Record<BuilderType, readonly SlotRule[]> = {
  skill: [
    {
      key: 'purpose',
      label: 'what it does',
      any: [
        ['body', 200],
        ['description', 40],
      ],
    },
    { key: 'trigger', label: 'the trigger', any: [['description', 60]] },
    { key: 'steps', label: 'the steps', any: [['body', 200]] },
    { key: 'name', label: 'a name', any: [['name', 1]] },
    { key: 'category', label: 'a category', any: [['category', 1]], optional: true },
  ],
  agent: [
    {
      key: 'role',
      label: 'the role',
      any: [
        ['body', 200],
        ['description', 40],
      ],
    },
    { key: 'description', label: 'what it is for', any: [['description', 60]] },
    { key: 'behaviour', label: 'how it works', any: [['body', 200]] },
    { key: 'name', label: 'a name', any: [['name', 1]] },
    { key: 'category', label: 'a category', any: [['category', 1]], optional: true },
  ],
  plugin: [
    { key: 'what', label: 'what it carries', any: [['description', 60]] },
    { key: 'name', label: 'a name', any: [['name', 1]] },
    { key: 'category', label: 'a category', any: [['category', 1]], optional: true },
  ],
}

export interface Slot {
  key: string
  label: string
  known: boolean
  optional: boolean
}

const textOf = (draft: Draft, key: keyof Draft) => {
  const value = draft[key]
  return typeof value === 'string' ? value.trim() : ''
}

export function localSlots(type: BuilderType, draft: Draft): Slot[] {
  return SLOT_RULES[type].map((rule) => ({
    key: rule.key,
    label: rule.label,
    optional: rule.optional === true,
    known: rule.any.some(([field, min]) => textOf(draft, field).length >= min),
  }))
}

export type ProgressStage =
  | { kind: 'reviewing' }
  | { kind: 'saved'; destination: string }
  | { kind: 'held'; reason: string }
  | { kind: 'form' }

export interface Progress {
  done: boolean
  lead: string
  text: string
  title?: string
}

export function progress(subject: Subject, stage: ProgressStage): Progress {
  if (stage.kind === 'reviewing')
    return {
      done: false,
      lead: 'With the reviewer',
      text: 'saving is closed until the verdict lands',
    }
  if (stage.kind === 'saved')
    return {
      done: true,
      lead: 'Saved',
      text: `it is in your ${stage.destination} — start typing to edit it`,
    }
  if (stage.kind === 'held') return { done: false, lead: 'Held', text: stage.reason }
  const slots = localSlots(subject.type, subject.draft)
  const required = slots.filter((slot) => !slot.optional)
  const open = required.filter((slot) => !slot.known)
  const optionalOpen = slots.filter((slot) => slot.optional && !slot.known).map((s) => s.label)
  const ready = canPublish(subject)
  const done = ready && open.length === 0
  const title = open.length
    ? `Still open: ${open.map((slot) => slot.label).join(', ')}`
    : 'Nothing left to settle.'
  if (done)
    return {
      done,
      lead: 'Ready',
      title,
      text: optionalOpen.length
        ? `you could still add ${optionalOpen.join(', ')}`
        : 'nothing left to settle',
    }
  const known = required.length - open.length
  const blocker = ready ? '' : publishBlocker(subject)
  let text: string
  if (!ready)
    text = blocker ? `needs ${blocker}` : `next: ${open[0]?.label ?? 'finish this item'}`
  else if (optionalOpen.length) text = `ready to save · you could still add ${optionalOpen.join(', ')}`
  else text = 'ready to save'
  return { done, lead: `${known} of ${required.length}`, text, title }
}

export function slugFromFilename(filename: string): string {
  return filename
    .replace(/\.[^./\\]+$/, '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 64)
}

export function parseFrontmatter(text: string): Record<string, string> {
  const match = /^---[ \t]*\r?\n([\s\S]*?)\r?\n---[ \t]*(?:\r?\n|$)/.exec(text)
  if (!match?.[1]) return {}
  const out: Record<string, string> = {}
  for (const line of match[1].split(/\r?\n/)) {
    const kv = /^([A-Za-z_][A-Za-z0-9_-]{0,63})[ \t]*:[ \t]*(.*)$/.exec(line)
    if (!kv?.[1]) continue
    const value = (kv[2] ?? '')
      .trim()
      .replace(/^["']|["']$/g, '')
      .trim()
    if (value) out[kv[1].toLowerCase()] = value
  }
  return out
}

export type FillableField = 'name' | 'description' | 'category'

export interface Filled {
  draft: Draft
  filled: FillableField[]
}

export function fillFromFrontmatter(
  draft: Draft,
  text: string,
  categories: readonly string[],
): Filled {
  const fm = parseFrontmatter(text)
  const next = { ...draft }
  const filled: FillableField[] = []
  if (!trimmed(next.name) && fm.name && NAME_RE.test(fm.name)) {
    next.name = fm.name
    filled.push('name')
  }
  if (!trimmed(next.description) && fm.description) {
    next.description = fm.description.slice(0, 500)
    filled.push('description')
  }
  const wanted = fm.category?.toLowerCase()
  const hit = wanted ? categories.find((category) => category.toLowerCase() === wanted) : undefined
  if (!next.category && hit) {
    next.category = hit
    filled.push('category')
  }
  return { draft: next, filled }
}

export function fillFromManifest(
  draft: Draft,
  manifest: { name?: string | null; description?: string | null },
): Filled {
  const next = { ...draft }
  const filled: FillableField[] = []
  if (!trimmed(next.name) && manifest.name && NAME_RE.test(manifest.name)) {
    next.name = manifest.name
    filled.push('name')
  }
  if (!trimmed(next.description) && manifest.description) {
    next.description = manifest.description.slice(0, 500)
    filled.push('description')
  }
  return { draft: next, filled }
}

export function filePreview(body: string): string {
  const lines = body.split(/\n/)
  return lines.slice(0, PREVIEW_LINES).join('\n') + (lines.length > PREVIEW_LINES ? '\n…' : '')
}

export function lineCount(body: string): string {
  return plural(body.split(/\n/).length, 'line')
}
