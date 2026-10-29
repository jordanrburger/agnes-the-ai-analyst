import { ApiError } from '../../api/errors'

export type ProblemField = 'name' | 'description' | 'category' | 'body' | 'bundle'

export const PROBLEM_FIELDS: readonly ProblemField[] = [
  'name',
  'description',
  'category',
  'body',
  'bundle',
]

export const isProblemField = (value: unknown): value is ProblemField =>
  PROBLEM_FIELDS.some((field) => field === value)

export interface Problem {
  field: ProblemField | null
  text: string
  detail: string
}

export interface Problems {
  lead: string
  list: Problem[]
  advisory: boolean
}

const ERROR_MESSAGES: Record<string, string> = {
  conflict_owner_name:
    'You already have an item with this name. Each owner needs unique names — pick a different one, or delete the existing item first.',
  conflict_global_suffix:
    'That name conflicts with another user’s published slug. Pick a different one.',
  invalid_name_format:
    'Name must be lowercase letters, digits and hyphens only, starting with a letter (max 64 characters).',
  title_required: 'Title is required.',
  title_too_long: 'Title is too long — max 100 characters.',
  what_it_does_too_long: 'What it does is too long — max 120 characters.',
  try_asking_too_long: 'Try asking is too long — max 200 characters.',
  tagline_too_long: 'Short description is too long — max 200 characters.',
  missing_name:
    'Name is required. Either fill it in here or add a `name:` field to your frontmatter.',
  invalid_type: 'Pick one of: skill, agent, or plugin.',
  invalid_category: 'Pick a category from your own groups, or leave it blank.',
  entity_not_found: 'That item no longer exists.',
  not_owner: 'You don’t own this item, so you can’t change it.',
  prior_version_pending:
    'A previous edit is still under review. Wait for the verdict before saving.',
  type_locked: 'Cannot change the type. Publish a new item if you need a different form factor.',
  zip_invalid: 'That file isn’t a valid ZIP archive.',
  zip_unsafe_path: 'The ZIP contains a path that escapes the archive, so it was not extracted.',
  zip_missing_claude_plugin_json:
    'A plugin .zip must contain a .claude-plugin/plugin.json file. If this is a skill folder — SKILL.md with supporting files — it is a skill, not a plugin: upload it on the Upload to Store page (/store/new) with the type Skill.',
  zip_multiple_plugins:
    'The ZIP contains more than one plugin (two .claude-plugin/plugin.json folders at the same level). Upload one plugin per ZIP.',
  plugin_json_invalid: 'The .claude-plugin/plugin.json file is not valid JSON.',
}

export const SKILL_ZIP_HINT =
  'A skill here is one Markdown file. To publish a skill folder — SKILL.md with supporting files — upload the .zip on the Upload to Store page (/store/new) with the type Skill.'

type Detail = Record<string, unknown>

const str = (value: unknown, fallback = '') => (typeof value === 'string' ? value : fallback)

const COMPOSE_MESSAGES: Record<string, (detail: Detail) => string> = {
  no_components: () => 'Add at least one skill or agent template first.',
  too_many_components: (d) =>
    `A plugin can hold at most ${String(d.limit)} items — this one has ${String(d.given)}.`,
  duplicate_component: () => 'The same item is in there twice.',
  component_not_found: () =>
    'One of the items is no longer in the Library. Remove it and try again.',
  component_type_unsupported: () =>
    'A plugin cannot contain another plugin. Remove it, or upload a packaged .zip instead.',
  component_bundle_missing: (d) =>
    `There are no files for “${str(d.component_name, 'one of the items')}” — it may still be under review. Remove it and try again.`,
  component_path_conflict: (d) =>
    `Two of the items ship the same file (${str(d.path)}). Leave one of them out.`,
  components_too_large: () => 'That selection is too big to bundle. Pick fewer items.',
  components_empty: () => 'The selected items contributed no files.',
}

const isRecord = (value: unknown): value is Detail =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const records = (value: unknown): unknown[] => (Array.isArray(value) ? value : [])

export function humanizeError(code: string): string {
  if (!code) return ''
  const known = ERROR_MESSAGES[code] ?? ERROR_MESSAGES[code.split(':', 1)[0] ?? '']
  return known ?? code
}

const composeMessage = (detail: Detail): string | null => {
  const code = str(detail.code)
  const message = COMPOSE_MESSAGES[code]
  return message ? message(detail) : null
}

const checkPhases = (detail: Detail): [string, Detail][] =>
  isRecord(detail.checks)
    ? Object.entries(detail.checks).flatMap(([phase, result]) =>
        isRecord(result) ? [[phase, result] as [string, Detail]] : [],
      )
    : []

export function errMessage(detail: unknown, status: number): string {
  if (detail === null || detail === undefined) return `HTTP ${status}`
  if (typeof detail === 'string') return humanizeError(detail)
  if (Array.isArray(detail))
    return detail
      .map((item) =>
        isRecord(item) ? str(item.msg) || str(item.code) || JSON.stringify(item) : String(item),
      )
      .join('; ')
  if (!isRecord(detail)) return `HTTP ${status}`
  const hints = checkPhases(detail).flatMap(([, result]) =>
    records(result.issues).flatMap((issue) =>
      isRecord(issue) && (str(issue.hint) || str(issue.code))
        ? [str(issue.hint) || str(issue.code)]
        : [],
    ),
  )
  if (hints.length) return hints.join(' ')
  const composed = composeMessage(detail)
  if (composed) return composed
  if (str(detail.code)) return humanizeError(str(detail.code))
  return str(detail.detail) || `HTTP ${status}`
}

export function failureText(error: unknown): string {
  if (error instanceof ApiError) return errMessage(error.detail, error.status)
  return error instanceof Error ? error.message : String(error)
}

export function headline(text: string): string {
  const value = text.trim()
  const match = /^[^.!?]+[.!?]/.exec(value)
  return match ? match[0].trim() : value
}

const OFF_SURFACE_RE =
  /\.claude-plugin|plugin\.json|--description flag|upload form|the ZIP|re-upload/i

export function trimHint(text: string): string {
  const whole = text.trim()
  const sentences = whole.match(/[^.!?]+[.!?]*\s*/g) ?? []
  const kept = sentences.filter((sentence) => !OFF_SURFACE_RE.test(sentence))
  return kept.length ? kept.join('').trim() : whole
}

const BLOCKING_PHASES = new Set(['manifest', 'content', 'static_security'])

function issueField(issue: Detail, bundle: boolean): ProblemField | null {
  const file = str(issue.file)
  if (str(issue.code) === 'body_too_short') return 'body'
  if (bundle) return 'bundle'
  if (
    file === '<submission>' ||
    /\.(md|markdown)$/i.test(file) ||
    file.startsWith('.claude-plugin')
  )
    return 'description'
  return null
}

export function problemsFrom(error: unknown, bundle: boolean): Problem[] {
  const detail = error instanceof ApiError ? error.detail : undefined
  const out: Problem[] = []
  const seen = new Set<string>()
  const push = (field: ProblemField | null, text: string, key?: string) => {
    if (!text) return
    const id = key ?? `${String(field)}|${text}`
    if (seen.has(id)) return
    seen.add(id)
    out.push({ field, text: field ? headline(text) : text, detail: text })
  }
  if (isRecord(detail)) {
    for (const [phase, result] of checkPhases(detail)) {
      if (!BLOCKING_PHASES.has(phase) || result.status === 'pass') continue
      for (const issue of [...records(result.issues), ...records(result.findings)]) {
        if (typeof issue === 'string') {
          push(null, issue.replace(/_/g, ' '), `${phase}|${issue}`)
          continue
        }
        if (!isRecord(issue)) continue
        if (phase === 'static_security') {
          const where = str(issue.file)
            ? ` (${str(issue.file)}${issue.line ? `:${String(issue.line)}` : ''})`
            : ''
          push(
            null,
            `${str(issue.reason) || str(issue.category) || 'Security finding'}${where}`,
            `${phase}|${str(issue.category)}|${str(issue.file)}|${String(issue.line ?? '')}`,
          )
          continue
        }
        const field = issueField(issue, bundle)
        push(
          field,
          trimHint(str(issue.hint) || str(issue.code) || phase),
          `${String(field)}|${str(issue.code) || phase}`,
        )
      }
    }
    const composed = composeMessage(detail)
    if (composed) push('bundle', composed, `compose|${str(detail.code)}`)
  }
  if (!out.length) push(null, failureText(error) || 'Something went wrong.')
  return out
}

export interface FieldIssue {
  field: string
  message: string
}

export function problemsFromFieldIssues(issues: readonly FieldIssue[]): Problem[] {
  return issues.map((issue) => ({
    field: isProblemField(issue.field) ? issue.field : null,
    text: headline(issue.message),
    detail: issue.message,
  }))
}

export function fieldLabel(field: ProblemField, bodyLabel: string, contentsLabel: string): string {
  if (field === 'body') return bodyLabel
  if (field === 'bundle') return contentsLabel
  if (field === 'category') return 'Category'
  return field === 'name' ? 'Name' : 'Description'
}

export function problemsTitle({ lead, list, advisory }: Problems): string {
  if (advisory) return lead
  return `${lead} — ${list.length === 1 ? 'one thing to fix' : `${list.length} things to fix`}`
}
