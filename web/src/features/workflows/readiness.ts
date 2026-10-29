import type { WorkflowCheck, WorkflowReadiness } from './types'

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

export function isBlocking(check: WorkflowCheck): boolean {
  return (check.status === 'red' || check.status === 'unknown') && !isDisclosureRow(check)
}

export function checksNeedAttention(count: number): string {
  return count === 1 ? '1 check needs attention' : `${count} checks need attention`
}

export interface ReadinessBanner {
  tone: 'neutral' | 'danger'
  heading: string
  body: string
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
      body: `All checks passed. Confirm ${report.to_confirm_count === 1 ? '1 disclosure' : `${report.to_confirm_count} disclosures`} when activating.`,
    }
  return {
    tone: 'neutral',
    heading: report.readiness_state === 'active_ok' ? 'Active' : 'Ready to activate',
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
