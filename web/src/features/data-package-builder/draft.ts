export type Requirement = 'available' | 'required'

export const MAX_QUESTIONS = 12

export const MAX_QUESTION_LENGTH = 200

export const STATUSES = [
  { value: 'prod', label: 'Prod — ready for analyst use' },
  { value: 'poc', label: 'POC — try-before-you-buy' },
  { value: 'coming-soon', label: 'Coming soon — visible, not usable yet' },
  { value: 'draft', label: 'Draft — admin-only, hidden from analysts' },
]

export interface PackageDraft {
  name: string
  slug: string
  slugTouched: boolean
  description: string
  status: string
  category: string
  questions: string
  tables: string[]
  groups: Record<string, Requirement>
}

export interface TurnDraft {
  name: string
  description: string
  tables: string[]
  groups: string[]
  example_questions: string[]
}

export interface PackagePatch {
  name?: string | null
  description?: string | null
  tables?: string[] | null
  groups?: string[] | null
  example_questions?: string[] | null
}

export const EMPTY_DRAFT: PackageDraft = {
  name: '',
  slug: '',
  slugTouched: false,
  description: '',
  status: 'prod',
  category: '',
  questions: '',
  tables: [],
  groups: {},
}

export function slugify(name: string): string {
  return name
    .normalize('NFKD')
    .replace(/[̀-ͯ]/g, '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 64)
}

export function questionList(questions: string): string[] {
  return questions
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean)
}

export function withName(draft: PackageDraft, name: string): PackageDraft {
  return { ...draft, name, slug: draft.slugTouched ? draft.slug : slugify(name) }
}

export function toTurnDraft(draft: PackageDraft): TurnDraft {
  return {
    name: draft.name,
    description: draft.description,
    tables: draft.tables,
    groups: Object.keys(draft.groups),
    example_questions: questionList(draft.questions).slice(0, MAX_QUESTIONS),
  }
}

function union(current: string[], incoming: string[]): string[] {
  return [...current, ...incoming.filter((id) => !current.includes(id))]
}

export function applyPatch(
  draft: PackageDraft,
  patch: PackagePatch,
  sent: PackageDraft,
): PackageDraft {
  let next = { ...draft }
  if (patch.name != null && draft.name === sent.name) next = withName(next, patch.name)
  if (patch.description != null && draft.description === sent.description)
    next.description = patch.description
  if (patch.example_questions != null && draft.questions === sent.questions)
    next.questions = patch.example_questions.slice(0, MAX_QUESTIONS).join('\n')
  if (patch.tables) next.tables = union(draft.tables, patch.tables)
  if (patch.groups) {
    const groups = { ...draft.groups }
    for (const id of patch.groups) groups[id] ??= 'available'
    next.groups = groups
  }
  return next
}

export function sameDraft(a: PackageDraft, b: PackageDraft): boolean {
  return (
    JSON.stringify({ ...a, slugTouched: false }) === JSON.stringify({ ...b, slugTouched: false })
  )
}
