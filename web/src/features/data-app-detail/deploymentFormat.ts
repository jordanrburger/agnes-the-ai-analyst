import type { DataAppDeployment } from './types'
import { pluralize } from '../../patterns/pluralize'

export type DeployFinding = { rule_id?: string; message?: string; path?: string; lineno?: number }
export type DeployCheckReport = {
  status?: string
  finding_count?: number
  findings?: DeployFinding[]
  reason?: string
  truncated?: boolean
} | null

export type DeployCheckSummary = {
  sentence: string
  findings: { key: string; ruleId: string; message: string; where: string }[]
}

export function summarizeDeployCheck(report: DeployCheckReport | undefined): DeployCheckSummary {
  if (!report) return { sentence: 'Deploy check was not run', findings: [] }
  if (report.status === 'skipped') {
    return {
      sentence: report.reason
        ? `Deploy check was skipped: ${report.reason}`
        : 'Deploy check was skipped',
      findings: [],
    }
  }
  const count = report.finding_count ?? report.findings?.length ?? 0
  const findings = (report.findings ?? []).map((f, index) => ({
    key: `${f.rule_id ?? 'finding'}-${index}`,
    ruleId: f.rule_id ?? '',
    message: f.message ?? '',
    where: f.path ? (f.lineno ? `${f.path}:${f.lineno}` : f.path) : '',
  }))
  if (count === 0) return { sentence: 'Deploy check passed - no findings', findings }
  return {
    sentence: `Deploy check found ${pluralize(count, 'problem')}`,
    findings,
  }
}

export function durationWords(startedAt?: string | null, finishedAt?: string | null): string {
  if (!startedAt || !finishedAt) return '—'
  const seconds = Math.max(
    0,
    Math.round((new Date(finishedAt).getTime() - new Date(startedAt).getTime()) / 1000),
  )
  if (seconds < 60) return `${seconds} s`
  const minutes = Math.floor(seconds / 60)
  if (minutes < 60) return `${minutes} min ${seconds % 60} s`
  return `${Math.floor(minutes / 60)} h ${minutes % 60} min`
}

export function shortSha(sha: string | null | undefined): string {
  return sha ? sha.slice(0, 7) : '—'
}

export const STATE_LABEL: Record<string, string> = {
  succeeded: 'Succeeded',
  failed: 'Failed',
  deploying: 'Deploying',
  superseded: 'Superseded',
}

export function isApproved(d: Pick<DataAppDeployment, 'approval_state'>): boolean {
  return d.approval_state === 'final'
}

export function isDeployed(d: Pick<DataAppDeployment, 'state'>): boolean {
  return d.state === 'succeeded' || d.state === 'superseded'
}

export function triggerWords(
  d: Pick<DataAppDeployment, 'trigger' | 'rollback_of'>,
  shaOf: (deploymentId: string) => string | undefined,
): string {
  if (d.trigger === 'rollback') {
    const sha = d.rollback_of ? shaOf(d.rollback_of) : undefined
    return sha ? `Rollback of ${shortSha(sha)}` : 'Rollback'
  }
  if (d.trigger === 'wake-redeploy') return 'Redeploy after waking the app'
  if (d.trigger === 'publish') return 'Published from a draft'
  return 'Manual deploy'
}
