import type { WorkflowCheck, WorkflowReadiness } from './types'
import { pluralize } from '../../patterns/pluralize'

export function safeFixPath(link: string | null | undefined): string | null {
  if (typeof link !== 'string' || link === '') return null
  if (!link.startsWith('/') || link.startsWith('//') || link.startsWith('/\\')) return null
  for (const char of link) {
    const code = char.charCodeAt(0)
    if (code <= 0x20 || code === 0x7f || char === '\\' || /\s/.test(char)) return null
  }
  return link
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

export interface ReadinessBanner {
  tone: 'neutral' | 'danger'
  heading: string
  body: string
}

function probeScopeNote(scope: WorkflowReadiness['probe_scope']): string {
  if (scope === 'live') return 'connections were checked live'
  if (scope === 'recent') return 'connections were judged from recent answers'
  return 'connections were not checked live'
}

export function readinessBanner(report: WorkflowReadiness): ReadinessBanner {
  const version = report.version_number ?? 'the latest'
  if (report.blocking_count > 0 || report.readiness_state === 'needs_attention')
    return {
      tone: 'danger',
      heading: 'Not ready yet',
      body:
        report.blocking_count > 0
          ? `${checksNeedAttention(report.blocking_count)} for version ${version}. Activating is blocked until they are fixed.`
          : `Version ${version} cannot be activated until the check passes.`,
    }
  if (report.to_confirm_count > 0)
    return {
      tone: 'neutral',
      heading: 'Ready to activate',
      body: `All checks passed. Confirm ${pluralize(report.to_confirm_count, 'disclosure')} when activating.`,
    }
  if (report.readiness_state === 'active_ok')
    return {
      tone: 'neutral',
      heading: 'Active',
      body: `Active: all performed readiness checks pass for version ${version}; ${probeScopeNote(report.probe_scope)}.`,
    }
  return {
    tone: 'neutral',
    heading: 'Ready to activate',
    body: `Every check passed for version ${version}. Nothing here called a model.`,
  }
}

export function positiveInteger(raw: string | null | undefined): number | null {
  if (typeof raw !== 'string' || !/^[1-9]\d{0,8}$/.test(raw)) return null
  return Number(raw)
}

export function readinessHref(id: string, version: number | null): string {
  const base = `/workflows/${encodeURIComponent(id)}?tab=readiness`
  return version === null ? base : `${base}&version=${version}`
}
