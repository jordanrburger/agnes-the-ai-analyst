import type { ConnectionIssue, RunFix, ScheduleRow } from '../agent-schedules/types'

export type AgentFixKind = 'retry' | 'allow_tool' | 'sign_in' | 'answer' | 'open'

export interface AgentFix {
  kind: AgentFixKind
  label: string
  title?: string
  href?: string
  agentId?: string
  agentName?: string
  slug?: string
  scheduleId?: string
  tool?: string
  sourceId?: string
  sourceName?: string
  runId?: string
  settles?: boolean
}

export const FIX_LABELS: Record<AgentFixKind, string> = {
  retry: 'Retry',
  allow_tool: 'Allow tool',
  sign_in: 'Sign in again',
  answer: 'Answer',
  open: 'Open',
}

const APPROVALS = 'approvals'
const PLUGIN_SOURCE = /^mcp_source:(.+)$/

function parseHref(href: string | null | undefined): URL | null {
  if (!href) return null
  try {
    return new URL(href, 'http://agnes.invalid')
  } catch {
    return null
  }
}

export function approvalTarget(
  href: string | null | undefined,
): { agentId: string; tool: string } | null {
  const url = parseHref(href)
  if (!url || url.searchParams.get('section') !== APPROVALS) return null
  const agentId = url.searchParams.get('open')
  const tool = url.searchParams.get('tool')
  return agentId && tool ? { agentId, tool } : null
}

export function connectionSource(href: string | null | undefined): string | null {
  const url = parseHref(href)
  if (!url) return null
  if (url.pathname === '/settings/connections') return url.searchParams.get('source')
  const match = PLUGIN_SOURCE.exec(url.searchParams.get('sel') ?? '')
  return match?.[1] ?? null
}

function signInFix(issue: ConnectionIssue, base: Partial<AgentFix>): AgentFix {
  if (issue.auth_kind !== 'oauth')
    return {
      ...base,
      kind: 'open',
      label: issue.kind === 'expired' ? 'Reconnect' : 'Connect',
      title: `${issue.kind === 'expired' ? 'Reconnect' : 'Connect'} ${issue.name}`,
      href: issue.href,
    }
  return {
    ...base,
    kind: 'sign_in',
    label: issue.kind === 'expired' ? FIX_LABELS.sign_in : 'Sign in',
    title: `Sign in to ${issue.name}`,
    href: issue.href,
    sourceId: issue.id,
    sourceName: issue.name,
  }
}

export interface FixSource {
  fix?: RunFix | null
  errorCode?: string | null
  status?: string | null
}

export function fixFrom(
  source: FixSource,
  base: Partial<AgentFix>,
  issues: ConnectionIssue[] = [],
): AgentFix | null {
  const fix = source.fix
  if (source.errorCode === 'mcp_auth_failed' && issues[0]) return signInFix(issues[0], base)
  if (!fix) return null
  if (source.status === 'needs_input' && fix.kind === 'conversation' && fix.href)
    return { ...base, kind: 'answer', label: FIX_LABELS.answer, href: fix.href }
  const approval = approvalTarget(fix.href)
  if (approval)
    return {
      ...base,
      kind: 'allow_tool',
      label: FIX_LABELS.allow_tool,
      title: fix.reason ?? fix.label,
      href: fix.href ?? undefined,
      agentId: approval.agentId,
      tool: approval.tool,
    }
  if (fix.kind === 'retry' && base.slug && base.scheduleId)
    return { ...base, kind: 'retry', label: FIX_LABELS.retry, title: fix.reason ?? undefined }
  if (fix.href)
    return {
      ...base,
      kind: 'open',
      label: FIX_LABELS.open,
      title: fix.reason ?? fix.label,
      href: fix.href,
    }
  return null
}

export function scheduleFix(schedule: ScheduleRow): AgentFix | null {
  const summary = schedule.attention_summary
  const base: Partial<AgentFix> = {
    agentId: schedule.agent_id,
    agentName: schedule.agent_name ?? undefined,
    slug: schedule.agent_slug ?? undefined,
    scheduleId: schedule.id,
  }
  const failed = schedule.last_run?.status === 'failed' || schedule.last_run?.status === 'error'
  const fix = fixFrom(
    {
      fix: summary?.fix,
      errorCode: summary?.last_error_code,
      status: summary?.last_status,
    },
    base,
    summary || failed ? schedule.connection_issues : [],
  )
  if (!fix || !summary) return fix
  const asking = schedule.attention_run_ids ?? []
  if (asking.length === 1) return { ...fix, runId: asking[0] }
  return summary.all_failed && fix.kind === 'retry' ? { ...fix, settles: true } : fix
}

export function asksOwner(schedule: ScheduleRow): boolean {
  return schedule.attention_count > 0 && schedule.attention_summary != null
}

export function agentFix(agentId: string, schedules: ScheduleRow[] | null | undefined) {
  const own = (schedules ?? []).filter((s) => s.agent_id === agentId && asksOwner(s))
  const fixes = own.map(scheduleFix).filter((fix): fix is AgentFix => fix !== null)
  const oneClick = fixes.find((fix) => fix.kind !== 'open' && fix.kind !== 'answer')
  return { fix: oneClick ?? fixes[0] ?? null, schedules: own }
}
