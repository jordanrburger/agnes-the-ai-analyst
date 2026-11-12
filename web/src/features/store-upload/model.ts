import { ApiError } from '../../api/errors'
import type { DryRun } from './api'

export const TYPES = [
  { value: 'skill', label: 'Skill', description: 'Folder with SKILL.md' },
  { value: 'agent', label: 'Agent', description: '.md file with name + description frontmatter' },
  { value: 'plugin', label: 'Plugin', description: 'Directory with .claude-plugin/plugin.json' },
] as const

export type EntityType = (typeof TYPES)[number]['value']

export function isEntityType(value: unknown): value is EntityType {
  return TYPES.some((type) => type.value === value)
}

export const TITLE_MAX = 100
export const TAGLINE_MAX = 200

export function humanizeName(name: string, acronyms: Record<string, string>): string {
  return name
    .split('-')
    .filter(Boolean)
    .map(
      (token) =>
        acronyms[token.toLowerCase()] ?? token[0]!.toUpperCase() + token.slice(1).toLowerCase(),
    )
    .join(' ')
}

export function listingPath(name: string, owner: string): string {
  return name ? `/${name}-by-${owner || 'you'}` : `/your-name-by-${owner || 'you'}`
}

const MESSAGES: Record<string, string> = {
  invalid_type: 'Pick one of: skill, agent, or plugin.',
  zip_invalid: "That file isn't a valid ZIP archive.",
  zip_unsafe_path: 'The ZIP contains a path that escapes the archive — refuse to extract.',
  zip_missing_skill_md: 'A Skill ZIP must contain a SKILL.md file.',
  zip_missing_agent_md_with_frontmatter:
    'An Agent ZIP must contain a Markdown file with name + description in YAML frontmatter.',
  zip_missing_claude_plugin_json:
    'A Plugin ZIP must contain a .claude-plugin/plugin.json file. If this is a skill folder — SKILL.md with supporting files — switch the type to Skill.',
  zip_multiple_plugins:
    'The ZIP contains more than one plugin (two .claude-plugin/plugin.json folders at the same level). Upload one plugin per ZIP.',
  plugin_json_invalid: 'The .claude-plugin/plugin.json file is not valid JSON.',
  zip_looks_like_skill:
    'This ZIP contains a SKILL.md — looks like a Skill, not an Agent. Switch the type to Skill or remove SKILL.md.',
  zip_looks_like_plugin:
    'This ZIP contains a .claude-plugin/plugin.json — looks like a Plugin, not the type you picked. Switch the type to Plugin.',
  file_too_large: 'File too large — max 50 MB for the ZIP, 5 MB for photos, 10 MB per doc.',
  missing_name:
    'Name is required. Either fill it in here or add a `name:` field to your frontmatter.',
  invalid_name_format:
    'Name must be lowercase letters, digits, and hyphens only (max 64 characters).',
  invalid_category: 'Pick a category from your own groups, or leave it blank.',
  invalid_email: "Couldn't derive a username from your email. Contact your administrator.",
  conflict_owner_name:
    'You already have a Store entity with this name. Each owner needs unique names — pick a different one or delete the existing entity first.',
  title_required: 'Title is required.',
  title_too_long: 'Title is too long — max 100 characters.',
  tagline_too_long: 'Short description is too long — max 200 characters.',
  photo_unsupported_format: 'Photo must be JPG, PNG, or WebP.',
  entity_not_found: 'That entity no longer exists.',
  not_owner: "You don't own this entity, so you can't change it.",
}

const FIELD_LABEL: Record<string, string> = {
  'frontmatter.description': 'Description (top of the file, after `description:`)',
  'plugin.json.description': 'Description (in `.claude-plugin/plugin.json`)',
  description: 'Description (on the upload form)',
  body: 'Content (rest of the file after the description line)',
}

const CODE_LABEL: Record<string, string> = {
  empty: 'is missing',
  too_short: 'is too short',
  low_word_count: 'needs more distinct words',
  placeholder_text: 'still has placeholder text (TODO, template, etc.)',
  body_too_short: 'is too short',
}

type Bag = Record<string, unknown>

const isBag = (value: unknown): value is Bag =>
  typeof value === 'object' && value !== null && !Array.isArray(value)
const bag = (value: unknown): Bag => (isBag(value) ? value : {})
const list = (value: unknown): unknown[] => (Array.isArray(value) ? value : [])
const text = (value: unknown): string => (typeof value === 'string' ? value : '')

function capped(lines: string[], items: unknown[], cap: number, line: (item: Bag) => string[]) {
  for (const item of items.slice(0, cap)) lines.push(...line(bag(item)))
  if (items.length > cap) lines.push(`…and ${items.length - cap} more.`)
}

function manifestLines(lines: string[], manifest: unknown) {
  const issues = list(bag(manifest).issues)
  for (const issue of issues.slice(0, 5)) lines.push(`• manifest: ${String(issue)}`)
  if (issues.length > 5) lines.push(`…and ${issues.length - 5} more.`)
}

function contentLines(lines: string[], content: unknown) {
  const issues = list(bag(content).issues)
  if (issues.length === 0) return
  lines.push('', 'What needs fixing:')
  capped(lines, issues, 6, (issue) => {
    const kind = text(issue.component_type)
    const where =
      kind === 'submission'
        ? 'Description on the upload form'
        : `${kind ? kind[0]!.toUpperCase() + kind.slice(1) : 'Component'}${issue.name ? ` — ${text(issue.name)}` : ''}`
    const field = FIELD_LABEL[text(issue.field)] ?? (text(issue.field) || 'description')
    const code = CODE_LABEL[text(issue.code)] ?? (text(issue.code) || 'issue').replace(/_/g, ' ')
    return [`• ${where}`, `  ${field} ${code}.`, ...(issue.hint ? [`  ${text(issue.hint)}`] : [])]
  })
}

function securityLines(lines: string[], scan: unknown) {
  capped(lines, list(bag(scan).findings), 5, (finding) => [
    `• ${text(finding.file) || '?'}:${String(finding.line ?? '?')} — ${text(finding.reason) || text(finding.category) || 'security finding'}`,
  ])
}

export function uploadError(error: unknown): string {
  if (!(error instanceof ApiError)) return error instanceof Error ? error.message : String(error)
  const detail = error.detail
  if (!detail) return error.message || 'Something went wrong. Please try again.'
  if (isBag(detail)) {
    const code = text(detail.code)
    const checks = bag(detail.checks)
    const lines: string[] = []
    if (code === 'validation_failed') {
      lines.push('Bundle needs fixing before it can be submitted.')
      manifestLines(lines, checks.manifest)
      contentLines(lines, checks.content)
      lines.push('', 'Fix the issues above and try again. Nothing was uploaded.')
      return lines.join('\n')
    }
    if (code === 'security_blocked') {
      lines.push('Upload blocked: security review found risky patterns in the bundle.')
      securityLines(lines, checks.static_security)
      lines.push(
        '',
        'Nothing was uploaded. Remove the flagged code or secrets and try again.',
        'If a finding is a false positive, contact your administrator.',
      )
      return lines.join('\n')
    }
    if (code === 'quota_exceeded')
      return `Upload blocked: too many rejected uploads in the last 24 hours (${String(detail.blocked_in_last_24h ?? '?')}/${String(detail.limit ?? '?')}). ${text(detail.hint) || 'Wait for the window to reset.'}`
    if (code === 'conflict_owner_name')
      return [
        MESSAGES[code],
        `Existing item: ${text(detail.name)} (id ${text(detail.entity_id)}, status ${text(detail.status)})`,
        text(detail.hint),
      ]
        .filter(Boolean)
        .join('\n')
    if (code && MESSAGES[code]) return MESSAGES[code]
    if (code === 'plugin_name_too_long' && text(detail.message)) return text(detail.message)
    return `Upload failed: ${code || JSON.stringify(detail)}`
  }
  const raw = String(detail)
  return MESSAGES[raw] ?? MESSAGES[raw.split(':', 1)[0]!] ?? `Upload failed: ${raw}`
}

export function blockedEntity(error: unknown): string | null {
  if (!(error instanceof ApiError) || !isBag(error.detail)) return null
  return error.detail.code === 'submission_blocked' ? text(error.detail.entity_id) || null : null
}

export interface LintFinding {
  severity: string
  message: string
  docUrl: string
}

export function lintFindings(run: DryRun): LintFinding[] | null {
  if (!run.lint) return null
  return list(run.lint.findings).map((finding) => {
    const f = bag(finding)
    return { severity: text(f.severity), message: text(f.message), docUrl: text(f.doc_url) }
  })
}

export function reviewRejection(run: DryRun): string | null {
  if (run.llm_safe !== false || run.llm_error) return null
  const verdict = bag(run.llm_findings)
  const gates = list(verdict.blocked_by).map(text)
  if (gates.length > 0) return gateRejection(verdict, gates)
  const findings = list(verdict.findings)
  if (findings.length > 0)
    return `AI review failed: ${findings
      .map((f) => [text(bag(f).explanation), text(bag(f).fix_hint)].filter(Boolean).join(' — '))
      .join(' ')}`
  const issues = list(bag(verdict.content_quality).issues)
  if (issues.length > 0) return `AI review failed: ${issues.map(String).join(' ')}`
  if (verdict.summary) return `AI review failed: ${text(verdict.summary)}`
  return 'AI review did not pass.'
}

function gateRejection(verdict: Bag, gates: string[]): string | null {
  const parts: string[] = []
  if (gates.includes('security'))
    parts.push(
      `Security check failed: ${list(verdict.findings)
        .map((f) => [text(bag(f).explanation), text(bag(f).fix_hint)].filter(Boolean).join(' — '))
        .join(' ')}`,
    )
  if (gates.includes('content_quality'))
    parts.push(
      `Content-quality check failed: ${list(bag(verdict.content_quality).issues)
        .map((i) => [text(bag(i).issue), text(bag(i).hint)].filter(Boolean).join(' — '))
        .join(' ')}`,
    )
  return parts.length > 0 ? parts.join(' ') : null
}

const PREVIEW_FIELD: Record<string, string> = {
  'frontmatter.description': 'Description (top of the file)',
  'plugin.json.description': 'Description (in plugin.json)',
  description: 'Description',
  body: 'Content (rest of the file)',
}
const PREVIEW_CODE: Record<string, string> = {
  empty: 'is missing',
  too_short: 'is too short',
  low_word_count: 'needs more distinct words',
  placeholder_text: 'still has placeholder text',
  body_too_short: 'is too short',
}

export function componentIssue(raw: unknown): string {
  const issue = bag(raw)
  const field = PREVIEW_FIELD[text(issue.field)] ?? (text(issue.field) || 'Description')
  const code = PREVIEW_CODE[text(issue.code)] ?? (text(issue.code) || 'issue').replace(/_/g, ' ')
  return `${field} ${code}. ${text(issue.hint)}`.trim()
}
