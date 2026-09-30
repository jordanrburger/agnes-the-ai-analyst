import type { Column } from '../../patterns'
import type { StoreSubmissionAdminItem } from './types'

/** `_SUBMISSION_STATUS_LABEL` in app/web/router.py, duplicated here so the
    "Status" column reads the same friendly word the Jinja twin renders — a
    status this map does not cover (a future addition to the review
    pipeline) falls back to the raw value, exactly like the Python side. */
const STATUS_LABEL: Record<string, string> = {
  pending_inline: 'In review',
  pending_llm: 'In review',
  approved: 'Approved',
  blocked_inline: 'Blocked',
  blocked_llm: 'Blocked',
  review_error: 'Review error',
  overridden: 'Overridden',
  archived: 'Archived',
  deleted: 'Deleted',
  unpublished: 'Unpublished',
}

/** `strip_archive_suffix` (src/store_naming.py), duplicated here for the
    same reason as STATUS_LABEL above: strips the internal
    `__archived__<epoch>` rename marker so an Archived-chip row shows its
    original name. No-op on a plain name. */
export function storeDisplayName(name: string): string {
  return name.replace(/__archived__\d+$/, '')
}

/** `studio_suggestions.js`'s own `fmtTime` shape — a parse failure falls
    back to the raw string, never throws. */
export function fmtTime(t: string | null | undefined): string {
  if (!t) return ''
  try {
    return new Date(t).toLocaleString()
  } catch {
    return t
  }
}

/** `fmt_size` macro in admin_store_submissions.html. */
export function fmtSize(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined) return '—'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

// `inline_checks`/`llm_findings` are untyped JSON columns on the API side
// (OpenAPI describes them as `{[key: string]: unknown} | null` — see
// StoreSubmissionAdminItem in src/api/schema.d.ts), so the shape below is a
// local, best-effort read of the same fields the Jinja template's
// `{% for %}` loops iterate, not a server-verified contract.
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

/** One row's Findings cell text — `inline_checks`/`llm_findings` summarized
    the same way the Jinja template's `{% for %}` loops do. */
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

/** A clickable column header that reports the SAME key again (toggling
    asc/desc) or a new key (starting desc, matching the legacy `sort_link`
    macro's own default). `Column.header` is already `ReactNode` — no pattern
    change needed for a sortable header, only page-local behavior. */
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
      cell: (s) => <span className="ts">{fmtTime(s.created_at)}</span>,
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
              <span className="badge approved" style={{ marginLeft: 4 }}>
                current
              </span>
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
        <span className={`badge ${s.status}`} title={s.status}>
          {STATUS_LABEL[s.status] ?? s.status}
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
