import type { WorkflowCheck, WorkflowReadiness } from './types'
import { pluralize } from '../../patterns/pluralize'
import { workflowPage } from './paths'

export function safeFixPath(link: string | null | undefined): string | null {
  if (typeof link !== 'string' || link === '') return null
  if (!link.startsWith('/') || link.startsWith('//') || link.startsWith('/\\')) return null
  for (const char of link) {
    const code = char.charCodeAt(0)
    if (code <= 0x20 || code === 0x7f || char === '\\' || /\s/.test(char)) return null
  }
  return link
}

const OWN_PAGE = /^\/(?:workflows|admin\/service-workflows)\/([^/]+)\/?$/

function pageId(pathname: string): string | null {
  const id = OWN_PAGE.exec(pathname)?.[1]
  if (!id) return null
  try {
    return decodeURIComponent(id)
  } catch {
    return id
  }
}

export function fixHref(link: string | null | undefined, here: string): string | null {
  const href = safeFixPath(link)
  if (!href) return null
  const current = pageId(here)
  if (current === null) return href
  const target = new URL(href, 'https://agnes.invalid')
  if (pageId(target.pathname) !== current) return href
  target.searchParams.delete('designer')
  const rest = target.searchParams.toString()
  if (!rest && !target.hash) return null
  return `${here}${rest ? `?${rest}` : ''}${target.hash}`
}

const STEP_OF_PATH = /^do\.([A-Za-z0-9_]+)(?:\.|$)/

type StepRef = NonNullable<WorkflowCheck['steps']>[number]

function stepLabel(name: string): string {
  const words = name.replace(/[-_]+/g, ' ').trim()
  return words.charAt(0).toUpperCase() + words.slice(1)
}

function stepsOf(check: WorkflowCheck): StepRef[] {
  if (check.steps && check.steps.length > 0) return [...check.steps]
  const name = STEP_OF_PATH.exec(check.path ?? '')?.[1]
  return name ? [{ id: name, label: stepLabel(name) }] : []
}

export function groupChecks(checks: readonly WorkflowCheck[]): WorkflowCheck[] {
  const groups = new Map<string, WorkflowCheck[]>()
  for (const [index, check] of checks.entries()) {
    if (!check.message) {
      groups.set(`unnamed:${index}`, [check])
      continue
    }
    const key = [
      check.status,
      check.kind,
      check.code,
      check.subject ?? '',
      check.message,
      check.fix_text ?? '',
      check.fix_link ?? '',
    ].join('\u0000')
    groups.set(key, [...(groups.get(key) ?? []), check])
  }
  return [...groups.values()].map((members) => {
    const [first, ...rest] = members
    if (rest.length === 0) return first!
    const steps = new Map<string, StepRef>()
    for (const member of members)
      for (const step of stepsOf(member)) if (!steps.has(step.id)) steps.set(step.id, step)
    return { ...first!, steps: [...steps.values()] }
  })
}

export function isDisclosureRow(check: WorkflowCheck): boolean {
  return check.code === 'disclosure_unacknowledged'
}

const LENDER_CODES = new Set([
  'agent_loan_missing',
  'consent_missing',
  'consent_resources',
  'consent_outputs',
])

export function waitsForLender(check: WorkflowCheck): boolean {
  return check.status === 'red' && LENDER_CODES.has(check.code)
}

export function isBlocking(check: WorkflowCheck): boolean {
  return (check.status === 'red' || check.status === 'unknown') && !isDisclosureRow(check)
}

export function checksNeedAttention(count: number): string {
  return pluralize(count, 'check needs attention', 'checks need attention')
}

export function blockingProblems(report: WorkflowReadiness | undefined): number {
  if (!report || report.blocking_count <= 0) return 0
  return groupChecks(report.checks.filter(isBlocking)).length || report.blocking_count
}

export interface ReadinessBanner {
  tone: 'quiet' | 'warn' | 'danger'
  body: string
}

function probeScopeNote(scope: WorkflowReadiness['probe_scope'], canAsk: boolean): string {
  if (scope === 'live') return 'Connections were asked.'
  if (scope === 'recent') return 'Connections were judged from recent answers.'
  return canAsk
    ? 'Connections were not asked; Check connections asks them.'
    : 'Connections were not asked.'
}

export function readinessBanner(
  report: WorkflowReadiness,
  checks: readonly WorkflowCheck[],
  canAsk = true,
): ReadinessBanner {
  const version = report.version_number ?? 'the latest'
  const hasRed = checks.some((check) => check.status === 'red')
  if (report.blocking_count > 0)
    return {
      tone: hasRed ? 'danger' : 'warn',
      body: `${checksNeedAttention(blockingProblems(report))} for version ${version}. Activating waits for them.`,
    }
  if (report.readiness_state === 'needs_attention')
    return {
      tone: 'danger',
      body: `Version ${version} cannot be activated until the check passes.`,
    }
  const passing = pluralize(checks.filter((check) => check.status === 'ok').length, 'check')
  const lead = report.readiness_state === 'active_ok' ? 'Ready' : 'Ready to activate'
  const confirm =
    report.to_confirm_count > 0
      ? ` Confirm ${pluralize(report.to_confirm_count, 'disclosure')} when activating.`
      : ''
  return {
    tone: 'quiet',
    body: `${lead}: ${passing} pass for version ${version}.${confirm} ${probeScopeNote(report.probe_scope, canAsk)}`,
  }
}

export function positiveInteger(raw: string | null | undefined): number | null {
  if (typeof raw !== 'string' || !/^[1-9]\d{0,8}$/.test(raw)) return null
  return Number(raw)
}

export function readinessHref(
  id: string,
  version: number | null,
  instance?: boolean | null,
): string {
  const base = `${workflowPage(id, instance)}?tab=readiness`
  return version === null ? base : `${base}&version=${version}`
}
