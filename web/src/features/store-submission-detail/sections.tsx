import { Badge } from '@keboola/design'
import type { ReactNode } from 'react'
import {
  FactList,
  IndexBody,
  Note,
  RowActions,
  StateView,
  type Column,
  type DetailSection,
  type Fact,
} from '../../patterns'
import { fmtSize } from '../store-submissions/columns'
import { fmtUtc, relativeTime } from './format'
import { useNow } from './hooks'
import type {
  StoreSubmissionAdminItem,
  StoreSubmissionAuditRow,
  StoreSubmissionDetailResponse,
} from './types'

interface ManifestCheck {
  status?: string
  issues?: string[]
}
interface SecurityFinding {
  severity: string
  category: string
  file: string
  line: number
  reason: string
  snippet: string
}
interface StaticSecurityCheck {
  status?: string
  findings?: SecurityFinding[]
}
interface QualityCheck {
  status?: string
  template_placeholders?: number
  issues?: string[]
  template_recommendation?: string
}
interface InlineChecksShape {
  manifest?: ManifestCheck
  static_security?: StaticSecurityCheck
  quality?: QualityCheck
}

interface LlmFinding {
  severity: string
  category: string
  file: string
  explanation: string
  fix_hint?: string
}
interface ContentQualityIssue {
  file: string
  field: string
  issue: string
  hint?: string
}
interface ContentQuality {
  verdict?: string
  issues?: ContentQualityIssue[]
}
interface LlmFindingsShape {
  error?: string
  summary?: string
  risk_level?: string
  findings?: LlmFinding[]
  content_quality?: ContentQuality
  reused_from_submission_id?: string
}

type VerdictColor = 'green-inverse' | 'orange-inverse' | 'red' | 'blue-inverse' | 'gray-inverse'

function verdictColor(value: string | null | undefined): VerdictColor {
  if (!value) return 'gray-inverse'
  const v = value.toLowerCase()
  if (['pass', 'safe', 'low', 'approved'].includes(v)) return 'green-inverse'
  if (['warn', 'medium', 'pending_inline', 'pending_llm'].includes(v)) return 'orange-inverse'
  if (['fail', 'high', 'critical', 'blocked_inline', 'blocked_llm', 'review_error'].includes(v))
    return 'red'
  if (v === 'overridden') return 'blue-inverse'
  return 'gray-inverse'
}

function Verdict({ value, label }: { value: string; label?: string }) {
  return (
    <Badge variant="pill" color={verdictColor(value)}>
      {label ?? value}
    </Badge>
  )
}

function Vchip({ n }: { n?: number | null }) {
  if (!n) return null
  return <Verdict value="approved" label={`v${n}`} />
}

function RelativeTime({ iso }: { iso: string | null | undefined }) {
  const now = useNow(10000)
  if (!iso) return null
  return <span>{relativeTime(iso, now)}</span>
}

function Records<T>({
  rows,
  columns,
  rowKey,
  empty,
  rowActions,
}: {
  rows: T[]
  columns: Column<T>[]
  rowKey: (row: T) => string
  empty: string
  rowActions?: (row: T) => ReactNode
}) {
  return (
    <IndexBody
      columns={columns}
      rows={rows}
      rowKey={rowKey}
      state={rows.length > 0 ? 'ready' : 'empty'}
      messages={{ loading: empty, empty }}
      rowActions={rowActions}
    />
  )
}

interface Indexed<T> {
  index: number
  item: T
}

function indexed<T>(items: T[] | undefined): Indexed<T>[] {
  return (items ?? []).map((item, index) => ({ index, item }))
}

function indexKey<T>(row: Indexed<T>): string {
  return String(row.index)
}

function auditDetails(row: StoreSubmissionAuditRow): string {
  const params = (row.params ?? {}) as Record<string, unknown>
  const parts: string[] = []
  if (row.actor_email) parts.push(row.actor_email)
  if (typeof params.outcome === 'string') parts.push(`→ ${params.outcome}`)
  if (typeof params.risk_level === 'string') parts.push(`risk=${params.risk_level}`)
  if (typeof params.reason === 'string') parts.push(`"${params.reason.slice(0, 80)}"`)
  if (typeof params.renamed_to === 'string') parts.push(`→ ${params.renamed_to}`)
  if (typeof params.restored_from_version_no !== 'undefined')
    parts.push(`from v${String(params.restored_from_version_no)}`)
  return parts.join(' · ')
}

const AUDIT_COLUMNS: Column<StoreSubmissionAuditRow>[] = [
  {
    id: 'when',
    header: 'When',
    cell: (row) =>
      row.timestamp ? <time dateTime={row.timestamp}>{fmtUtc(row.timestamp)}</time> : null,
  },
  {
    id: 'action',
    header: 'Action',
    cell: (row) => {
      const params = (row.params ?? {}) as Record<string, unknown>
      return (
        <>
          <strong>{row.action}</strong>{' '}
          {typeof params.version_no !== 'undefined' && (
            <Verdict value="approved" label={`v${String(params.version_no)}`} />
          )}
        </>
      )
    },
  },
  { id: 'details', header: 'Details', cell: auditDetails },
  { id: 'ago', header: 'Ago', cell: (row) => <RelativeTime iso={row.timestamp} /> },
]

function Timeline({ rows }: { rows: StoreSubmissionAuditRow[] }) {
  return (
    <Records
      rows={rows}
      columns={AUDIT_COLUMNS}
      rowKey={(row) => row.id ?? `${row.action}-${row.timestamp ?? ''}`}
      empty="No recorded actions."
    />
  )
}

function deleteScopeHelp(d: StoreSubmissionDetailResponse): ReactNode {
  if (d.submission_delete_scope === 'gone') {
    return (
      <p>
        This item is already deleted — there is nothing left to remove. The submission record is
        kept on purpose: its verdict, size and hash stay readable under the <strong>Deleted</strong>{' '}
        filter.
      </p>
    )
  }
  if (d.submission_delete_scope === 'elsewhere') {
    const type = d.sub.type || 'item'
    return (
      <p>
        No delete here — people depend on this {type}: {d.delete_blocked_reason}. A rejected version
        never goes live on its own (the last approved one keeps serving), so nothing needs removing
        to keep users safe. Removing the whole {type} is an item-level decision: do it from{' '}
        <a href={d.entity_manage_url}>its own page</a>, where the confirm covers every version and
        install.
      </p>
    )
  }
  return null
}

function overrideAvailabilityHelp(sub: StoreSubmissionAdminItem): ReactNode {
  if (sub.status === 'approved') {
    return (
      <p>
        Already approved — no override needed. Use <strong>Rescan</strong> to re-evaluate against
        current rules; it may flip the verdict.
      </p>
    )
  }
  if (sub.status === 'overridden') {
    return <p>Already admin-overridden. Rescan to clear the override and re-evaluate.</p>
  }
  if (['blocked_inline', 'blocked_llm', 'review_error'].includes(sub.status) && !sub.entity_id) {
    return (
      <p>
        No override available — inline-blocked submissions are rolled back at upload time, so
        there's no bundle to publish. Submitter must fix and re-upload.
      </p>
    )
  }
  return null
}

function versionFact(d: StoreSubmissionDetailResponse): ReactNode {
  if (!d.submission_version_no) return '— (legacy or hash not in history)'
  return (
    <>
      <strong>v{d.submission_version_no}</strong>{' '}
      {d.entity_version_no && d.entity_version_no === d.submission_version_no ? (
        <Verdict value="approved" label="current" />
      ) : d.entity_version_no ? (
        `superseded — current is v${d.entity_version_no}`
      ) : null}
    </>
  )
}

function reviewedByFact(sub: StoreSubmissionAdminItem): ReactNode {
  if (sub.reviewed_by_model) return <code>{sub.reviewed_by_model}</code>
  if (sub.status === 'pending_llm' || sub.status === 'pending_inline') return '⟳ in flight'
  if (sub.status === 'blocked_inline') return '— (inline-blocked, LLM skipped)'
  if (sub.status === 'approved') return '— (guardrails disabled or no API key)'
  return '—'
}

function bundleStatusFact(sub: StoreSubmissionAdminItem): ReactNode {
  if (sub.bundle_purged_at) {
    return (
      <>
        <Verdict value="blocked_inline" label="purged" /> on{' '}
        <time dateTime={sub.bundle_purged_at}>{fmtUtc(sub.bundle_purged_at)}</time>
      </>
    )
  }
  if (sub.entity_id) return <Verdict value="approved" label="on disk" />
  return 'no bundle (legacy row)'
}

function overviewFacts(d: StoreSubmissionDetailResponse): Fact[] {
  const sub = d.sub
  return [
    { label: 'Status (verdict)', value: <Verdict value={sub.status} /> },
    {
      label: 'Entity lifecycle',
      value: d.entity_visibility_status ? (
        <>
          <Verdict value={d.entity_visibility_status} />
          {d.entity_visibility_status !== sub.status && ' live state — verdict immutable'}
        </>
      ) : (
        'entity gone'
      ),
    },
    { label: 'Version', value: versionFact(d) },
    { label: 'Bundle hash', value: sub.version ? <code>{sub.version}</code> : '—' },
    {
      label: 'Submitter',
      value: (
        <a href={`/admin/store/submissions?submitter=${encodeURIComponent(sub.submitter_id)}`}>
          {sub.submitter_email || sub.submitter_id}
        </a>
      ),
    },
    {
      label: 'Created',
      value: sub.created_at ? (
        <time dateTime={sub.created_at}>{fmtUtc(sub.created_at)}</time>
      ) : null,
    },
    {
      label: 'Last update',
      value: sub.updated_at ? (
        <>
          <time dateTime={sub.updated_at}>{fmtUtc(sub.updated_at)}</time> ·{' '}
          <RelativeTime iso={sub.updated_at} />
        </>
      ) : null,
    },
    { label: 'Reviewed by model', value: reviewedByFact(sub) },
    {
      label: 'Entity ID',
      value: sub.entity_id ? <code>{sub.entity_id}</code> : 'none — bundle purged or legacy row',
    },
    { label: 'Bundle size', value: fmtSize(sub.file_size) },
    {
      label: 'Bundle SHA256',
      value: sub.bundle_sha256 ? <code className="tw:break-all">{sub.bundle_sha256}</code> : '—',
    },
    { label: 'Bundle status', value: bundleStatusFact(sub) },
  ]
}

function overviewSection(d: StoreSubmissionDetailResponse): DetailSection {
  return {
    id: 'subdet-overview',
    title: 'Overview',
    body: (
      <>
        <FactList facts={overviewFacts(d)} />
        {deleteScopeHelp(d)}
        {overrideAvailabilityHelp(d.sub)}
      </>
    ),
  }
}

type Sibling = StoreSubmissionDetailResponse['sibling_submissions'][number]

function versionsSection(d: StoreSubmissionDetailResponse): DetailSection | null {
  if (d.sibling_submissions.length <= 1) return null
  const columns: Column<Sibling>[] = [
    {
      id: 'version',
      header: 'v#',
      cell: (s) => (
        <>
          {s.version_no ? <strong>v{s.version_no}</strong> : '—'}{' '}
          {s.version_no && s.version_no === d.entity_version_no && (
            <Verdict value="approved" label="current" />
          )}
        </>
      ),
    },
    {
      id: 'status',
      header: 'Status',
      cell: (s) => (s.status ? <Verdict value={s.status} /> : '—'),
    },
    { id: 'hash', header: 'Hash', cell: (s) => <code>{(s.version || '').slice(0, 12)}</code> },
    { id: 'reviewed', header: 'Reviewed by', cell: (s) => s.reviewed_by_model || '—' },
    {
      id: 'created',
      header: 'Created',
      cell: (s) =>
        s.created_at ? <time dateTime={s.created_at}>{fmtUtc(s.created_at)}</time> : null,
    },
  ]
  return {
    id: 'subdet-versions',
    title: `Submissions for this entity (${d.sibling_submissions.length})`,
    body: (
      <Records
        rows={d.sibling_submissions}
        columns={columns}
        rowKey={(s) => s.id}
        empty="No other submissions."
        rowActions={(s) =>
          s.is_current ? (
            'viewing'
          ) : (
            <RowActions actions={[{ label: 'Open →', href: `/admin/store/submissions/${s.id}` }]} />
          )
        }
      />
    ),
  }
}

function overrideHistorySection(d: StoreSubmissionDetailResponse): DetailSection | null {
  if (!d.sub.override_by) return null
  return {
    id: 'subdet-override',
    title: 'Override',
    body: (
      <FactList
        facts={[
          {
            label: 'Overridden by',
            value: <strong>{d.override_email || d.sub.override_by}</strong>,
          },
          ...(d.sub.updated_at
            ? [
                {
                  label: 'On',
                  value: <time dateTime={d.sub.updated_at}>{fmtUtc(d.sub.updated_at)}</time>,
                },
              ]
            : []),
          ...(d.sub.override_reason ? [{ label: 'Reason', value: d.sub.override_reason }] : []),
        ]}
      />
    ),
  }
}

function submissionActivitySection(d: StoreSubmissionDetailResponse): DetailSection | null {
  if (d.submission_audit_rows.length === 0) return null
  return {
    id: 'subdet-activity',
    title: 'Activity timeline',
    actions: <Vchip n={d.submission_version_no} />,
    body: (
      <>
        <p>
          Recorded actions for THIS submission row only — accept / verdict / rescan / override /
          retry / bundle download. Use this to confirm a verdict is fresh (timestamp on the latest{' '}
          <code>store.submission.rescan</code> row matches the time you clicked Rescan).
        </p>
        <Timeline rows={d.submission_audit_rows} />
      </>
    ),
  }
}

function entityActivitySection(d: StoreSubmissionDetailResponse): DetailSection | null {
  if (d.entity_audit_rows.length === 0) return null
  return {
    id: 'subdet-entity-activity',
    title: 'Entity activity (all versions)',
    body: (
      <>
        <p>
          Entity-wide events that apply to every version of this entity — creation, archive, install
          / uninstall, hard delete. Same content shows on every submission for this entity by
          design.
        </p>
        <Timeline rows={d.entity_audit_rows} />
      </>
    ),
  }
}

const ISSUE_COLUMNS: Column<Indexed<string>>[] = [
  { id: 'issue', header: 'Issue', cell: (row) => <code>{row.item}</code> },
]

function manifestSection(d: StoreSubmissionDetailResponse): DetailSection {
  const ic = (d.sub.inline_checks ?? {}) as InlineChecksShape
  return {
    id: 'subdet-manifest',
    title: 'Manifest check',
    actions: (
      <span className="tw:flex tw:items-center tw:gap-2">
        <Vchip n={d.submission_version_no} />
        {ic.manifest && <Verdict value={ic.manifest.status || 'pass'} />}
      </span>
    ),
    body: (
      <Records
        rows={indexed(ic.manifest?.issues)}
        columns={ISSUE_COLUMNS}
        rowKey={indexKey}
        empty="No manifest issues."
      />
    ),
  }
}

const SECURITY_COLUMNS: Column<Indexed<SecurityFinding>>[] = [
  { id: 'severity', header: 'Severity', cell: ({ item }) => <Verdict value={item.severity} /> },
  { id: 'category', header: 'Category', cell: ({ item }) => item.category },
  {
    id: 'location',
    header: 'File:line',
    cell: ({ item }) => (
      <code>
        {item.file}:{item.line}
      </code>
    ),
  },
  { id: 'reason', header: 'Reason', cell: ({ item }) => item.reason },
  { id: 'snippet', header: 'Snippet', cell: ({ item }) => <code>{item.snippet}</code> },
]

function staticSecuritySection(d: StoreSubmissionDetailResponse): DetailSection {
  const ic = (d.sub.inline_checks ?? {}) as InlineChecksShape
  return {
    id: 'subdet-security',
    title: 'Static security scan',
    actions: (
      <span className="tw:flex tw:items-center tw:gap-2">
        <Vchip n={d.submission_version_no} />
        {ic.static_security && <Verdict value={ic.static_security.status || 'pass'} />}
      </span>
    ),
    body: (
      <Records
        rows={indexed(ic.static_security?.findings)}
        columns={SECURITY_COLUMNS}
        rowKey={indexKey}
        empty="No security findings."
      />
    ),
  }
}

function qualitySection(d: StoreSubmissionDetailResponse): DetailSection {
  const ic = (d.sub.inline_checks ?? {}) as InlineChecksShape
  return {
    id: 'subdet-quality',
    title: 'Quality + templating',
    actions: (
      <span className="tw:flex tw:items-center tw:gap-2">
        <Vchip n={d.submission_version_no} />
        {ic.quality && <Verdict value={ic.quality.status || 'pass'} />}
      </span>
    ),
    body: ic.quality ? (
      <>
        <FactList
          facts={[
            {
              label: 'Template placeholders found',
              value: <strong>{ic.quality.template_placeholders ?? 0}</strong>,
            },
          ]}
        />
        {ic.quality.issues && ic.quality.issues.length > 0 && (
          <Records
            rows={indexed(ic.quality.issues)}
            columns={ISSUE_COLUMNS}
            rowKey={indexKey}
            empty="No quality issues."
          />
        )}
        {ic.quality.template_recommendation && (
          <Note tone="neutral">{ic.quality.template_recommendation}</Note>
        )}
      </>
    ) : (
      <StateView state="empty" message="No quality data." />
    ),
  }
}

const LLM_FINDING_COLUMNS: Column<Indexed<LlmFinding>>[] = [
  { id: 'severity', header: 'Severity', cell: ({ item }) => <Verdict value={item.severity} /> },
  { id: 'category', header: 'Category', cell: ({ item }) => item.category },
  { id: 'file', header: 'File', cell: ({ item }) => <code>{item.file}</code> },
  { id: 'explanation', header: 'Explanation', cell: ({ item }) => item.explanation },
  { id: 'fix', header: 'Fix hint', cell: ({ item }) => item.fix_hint || '' },
]

const CONTENT_ISSUE_COLUMNS: Column<Indexed<ContentQualityIssue>>[] = [
  { id: 'file', header: 'File', cell: ({ item }) => <code>{item.file}</code> },
  { id: 'field', header: 'Field', cell: ({ item }) => <code>{item.field}</code> },
  { id: 'issue', header: 'Issue', cell: ({ item }) => item.issue },
  { id: 'hint', header: 'Suggested rewrite', cell: ({ item }) => item.hint || '' },
]

function llmBody(sub: StoreSubmissionAdminItem): ReactNode {
  const llm = sub.llm_findings as LlmFindingsShape | null | undefined
  if (!llm) {
    if (sub.status === 'pending_inline' || sub.status === 'pending_llm') {
      return <StateView state="loading" message="Review still in progress…" />
    }
    return <StateView state="empty" message="No LLM verdict (review skipped or not yet run)." />
  }
  if (llm.error) {
    return (
      <StateView
        state="failed"
        message={
          <>
            <strong>Error:</strong> {llm.error}
          </>
        }
      />
    )
  }
  const findings = indexed(llm.findings)
  const qualityIssues = indexed(llm.content_quality?.issues)
  return (
    <>
      {llm.summary && <p>{llm.summary}</p>}
      {findings.length > 0 && (
        <>
          <h3 className="tw:mt-5 tw:mb-2 tw:text-xs tw:font-semibold tw:uppercase tw:tracking-wide tw:text-neutral-500">
            Security findings
          </h3>
          <Records
            rows={findings}
            columns={LLM_FINDING_COLUMNS}
            rowKey={indexKey}
            empty="No security findings."
          />
        </>
      )}
      {qualityIssues.length > 0 && (
        <>
          <h3 className="tw:mt-5 tw:mb-2 tw:text-xs tw:font-semibold tw:uppercase tw:tracking-wide tw:text-neutral-500">
            Content quality issues{' '}
            <Verdict
              value={llm.content_quality?.verdict === 'fail' ? 'fail' : 'safe'}
              label={llm.content_quality?.verdict}
            />
          </h3>
          <Records
            rows={qualityIssues}
            columns={CONTENT_ISSUE_COLUMNS}
            rowKey={indexKey}
            empty="No content quality issues."
          />
        </>
      )}
      {findings.length === 0 &&
        qualityIssues.length === 0 &&
        (sub.status === 'blocked_llm' || sub.status === 'review_error' ? (
          <StateView
            state="failed"
            message={
              <>
                <strong>Blocked but no findings recorded.</strong> This is usually a transient LLM
                non-determinism: the reviewer returned a fail verdict without enumerating the
                offending items. Click <em>Rescan</em> to re-run the pipeline, or <em>Override</em>{' '}
                with a written reason if you've verified the bundle offline.
              </>
            }
          />
        ) : (
          <StateView state="empty" message="No findings — model verdict was clean." />
        ))}
      {llm.reused_from_submission_id && (
        <p>
          ✓ Verdict reused from prior approved submission{' '}
          <a href={`/admin/store/submissions/${llm.reused_from_submission_id}`}>
            {llm.reused_from_submission_id.slice(0, 8)}
          </a>{' '}
          (byte-identical bundle — LLM was not re-called).
        </p>
      )}
    </>
  )
}

function llmReviewSection(d: StoreSubmissionDetailResponse): DetailSection {
  const llm = d.sub.llm_findings as LlmFindingsShape | null | undefined
  return {
    id: 'subdet-llm',
    title: 'LLM security review',
    actions: (
      <span className="tw:flex tw:items-center tw:gap-2">
        <Vchip n={d.submission_version_no} />
        {llm?.risk_level && <Verdict value={llm.risk_level} />}
      </span>
    ),
    body: llmBody(d.sub),
  }
}

function otherAttemptsSection(d: StoreSubmissionDetailResponse): DetailSection | null {
  if (d.other_count === 0) return null
  return {
    id: 'subdet-other-attempts',
    title: 'Other attempts',
    body: (
      <a href={`/admin/store/submissions?submitter=${encodeURIComponent(d.sub.submitter_id)}`}>
        View {d.other_count} other submission{d.other_count === 1 ? '' : 's'} by{' '}
        {d.sub.submitter_email || d.sub.submitter_id} →
      </a>
    ),
  }
}

export function mainSections(d: StoreSubmissionDetailResponse): DetailSection[] {
  return [
    overviewSection(d),
    versionsSection(d),
    overrideHistorySection(d),
    submissionActivitySection(d),
    entityActivitySection(d),
    manifestSection(d),
    staticSecuritySection(d),
    qualitySection(d),
    llmReviewSection(d),
    otherAttemptsSection(d),
  ].filter((s): s is DetailSection => s !== null)
}
