import { Badge } from '@keboola/design'
import { StatusMark, Timestamp, type Column } from '../../patterns'
import { sentenceWord, type StatusTone } from '../../patterns/statusWords'
import type { StoreSubmissionAdminItem } from './types'

const STATUS: Record<string, { tone: StatusTone; label: string }> = {
  pending_inline: { tone: 'running', label: 'In review' },
  pending_llm: { tone: 'draft', label: 'In review' },
  approved: { tone: 'ready', label: 'Approved' },
  blocked_inline: { tone: 'failed', label: 'Blocked' },
  blocked_llm: { tone: 'failed', label: 'Blocked' },
  review_error: { tone: 'failed', label: 'Review error' },
  overridden: { tone: 'ready', label: 'Overridden' },
  archived: { tone: 'stopped', label: 'Archived' },
  deleted: { tone: 'stopped', label: 'Deleted' },
  unpublished: { tone: 'paused', label: 'Unpublished' },
}

export function submissionStatus(status: string): { tone: StatusTone; label: string } {
  return STATUS[status] ?? { tone: 'draft', label: sentenceWord(status) }
}

export function storeDisplayName(name: string): string {
  return name.replace(/__archived__\d+$/, '')
}

export function fmtSize(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined) return '—'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

interface InlineChecksShape {
  static_security?: {
    findings?: Array<{ severity: string; file: string; line: number; reason: string }>
  }
  manifest?: { issues?: string[] }
}
interface LlmFindingsShape {
  summary?: string
  risk_level?: string
  error?: string
}

export function findingsText(item: StoreSubmissionAdminItem): string {
  const lines: string[] = []
  const inlineChecks = item.inline_checks as InlineChecksShape | null | undefined
  const llmFindings = item.llm_findings as LlmFindingsShape | null | undefined
  const staticFindings = inlineChecks?.static_security?.findings
  if (Array.isArray(staticFindings)) {
    for (const f of staticFindings) {
      lines.push(`[${f.severity}] ${f.file}:${f.line} — ${f.reason}`)
    }
  }
  const manifestIssues = inlineChecks?.manifest?.issues
  if (Array.isArray(manifestIssues) && manifestIssues.length > 0) {
    lines.push(`manifest: ${manifestIssues.join(', ')}`)
  }
  if (llmFindings?.summary) {
    lines.push(`llm: ${llmFindings.risk_level ?? ''} — ${llmFindings.summary}`)
  }
  if (llmFindings?.error) {
    lines.push(`error: ${llmFindings.error}`)
  }
  return lines.join('\n')
}

export type SortKey = 'created_at' | 'name' | 'status' | 'file_size'

function SortHeader({
  label,
  sortKey,
  sort,
  order,
  onSort,
}: {
  label: string
  sortKey: SortKey
  sort: string
  order: 'asc' | 'desc'
  onSort: (key: SortKey) => void
}) {
  const active = sort === sortKey
  return (
    <button type="button" className="subs-sort" onClick={() => onSort(sortKey)}>
      {label}
      {active ? (order === 'asc' ? ' ↑' : ' ↓') : ''}
    </button>
  )
}

export function submissionColumns(
  sort: string,
  order: 'asc' | 'desc',
  onSort: (key: SortKey) => void,
): Column<StoreSubmissionAdminItem>[] {
  const sortHeader = (label: string, key: SortKey) => (
    <SortHeader label={label} sortKey={key} sort={sort} order={order} onSort={onSort} />
  )
  return [
    {
      id: 'when',
      header: sortHeader('When', 'created_at'),
      cell: (s) => (
        <span className="ts">
          <Timestamp value={s.created_at} />
        </span>
      ),
    },
    {
      id: 'submitter',
      header: 'Submitter',
      cell: (s) => <span className="submitter">{s.submitter_email || s.submitter_id}</span>,
    },
    {
      id: 'name',
      header: sortHeader('Type / name', 'name'),
      cell: (s) => (
        <>
          <span style={{ color: 'var(--text-secondary, #6b7280)', fontSize: 11 }}>{s.type}</span>{' '}
          <a href={`/admin/store/submissions/${s.id}`}>
            <strong>{storeDisplayName(s.name)}</strong>
          </a>
        </>
      ),
    },
    {
      id: 'version_no',
      header: 'v#',
      headTitle:
        "Human version index (v1, v2, …) derived from the entity's version_history. Hash shown below.",
      cell: (s) =>
        s.version_no ? (
          <>
            <strong>v{s.version_no}</strong>
            {s.entity_version_no && s.entity_version_no === s.version_no ? (
              <Badge variant="pill" color="blue-inverse" className="tw:ml-1">
                Current
              </Badge>
            ) : null}
          </>
        ) : (
          <span style={{ color: 'var(--text-secondary, #9ca3af)' }}>—</span>
        ),
    },
    {
      id: 'hash',
      header: 'Hash',
      cell: (s) => <code style={{ fontSize: 11 }}>{s.version ? s.version.slice(0, 12) : ''}</code>,
    },
    {
      id: 'status',
      header: sortHeader('Status', 'status'),
      cell: (s) => (
        <span title={s.status}>
          <StatusMark {...submissionStatus(s.status)} />
        </span>
      ),
    },
    {
      id: 'size',
      header: sortHeader('Size', 'file_size'),
      cell: (s) => (
        <span style={{ color: 'var(--text-secondary, #6b7280)' }}>{fmtSize(s.file_size)}</span>
      ),
    },
    {
      id: 'findings',
      header: 'Findings',
      className: 'findings',
      cell: (s) => findingsText(s),
    },
    {
      id: 'model',
      header: 'Model',
      cell: (s) => (
        <span style={{ fontSize: 11, color: 'var(--text-secondary, #6b7280)' }}>
          {s.reviewed_by_model || ''}
        </span>
      ),
    },
  ]
}
