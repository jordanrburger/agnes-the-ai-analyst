import { AppLink } from '../../patterns/AppLink'
import { Badge } from '@keboola/design'
import { Fragment, type ReactNode } from 'react'
import {
  FactList,
  IndexBody,
  Note,
  RowActions,
  StateView,
  StatusMark,
  Timestamp,
  type Column,
  type DetailSection,
  type Fact,
} from '../../patterns'
import type {
  StoreSubmissionAdminItem,
  StoreSubmissionAuditRow,
  StoreSubmissionDetailResponse,
} from './types'
import { sentenceWord, type StatusTone } from '../../patterns/statusWords'
import { submissionStatus } from '../store-submissions/columns'
import { pluralWord } from '../../patterns/pluralize'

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

function verdictTone(value: string): StatusTone {
  const v = value.toLowerCase()
  if (['pass', 'safe'].includes(v)) return 'ready'
  if (v === 'warn') return 'needs-you'
  if (v === 'fail') return 'failed'
  return submissionStatus(v).tone
}

function verdictWord(value: string): string {
  const v = value.toLowerCase()
  return ['pass', 'safe', 'warn', 'fail'].includes(v) ? sentenceWord(v) : submissionStatus(v).label
}

function Verdict({ value, label }: { value: string; label?: string }) {
  return <StatusMark tone={verdictTone(value)} label={label ?? verdictWord(value)} />
}

function Severity({ value }: { value: string }) {
  const v = value.toLowerCase()
  const color =
    v === 'high' || v === 'critical'
      ? 'orange-inverse'
      : v === 'medium'
        ? 'amber-inverse'
        : 'gray-inverse'
  return (
    <Badge variant="pill" color={color}>
      {sentenceWord(value)}
    </Badge>
  )
}

function Version({ label, current }: { label: string; current?: boolean }) {
  return (
    <Badge variant="pill" color={current ? 'blue-inverse' : 'gray-inverse'}>
      {label}
    </Badge>
  )
}

function Vchip({ n }: { n?: number | null }) {
  if (!n) return null
  return <Version label={`v${n}`} />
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
    cell: (row) => (row.timestamp ? <Timestamp value={row.timestamp} /> : null),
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
            <Version label={`v${String(params.version_no)}`} />
          )}
        </>
      )
    },
  },
  { id: 'details', header: 'Details', cell: auditDetails },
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
        <AppLink href={d.entity_manage_url}>its own page</AppLink>, where the confirm covers every
        version and install.
      </p>
    )
  }
  return null
}

function overrideAvailabilityHelp(sub: StoreSubmissionAdminItem): ReactNode {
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

function bundleStatusFact(sub: StoreSubmissionAdminItem): ReactNode {
  if (sub.bundle_purged_at) {
    return (
      <>
        <StatusMark tone="stopped" label="Purged" /> on <Timestamp value={sub.bundle_purged_at} />
      </>
    )
  }
  if (sub.entity_id) return <StatusMark tone="ready" label="On disk" />
  return 'no bundle (legacy row)'
}

function referenceFacts(d: StoreSubmissionDetailResponse): Fact[] {
  const sub = d.sub
  return [
    { label: 'Submission ID', value: <code>{sub.id}</code> },
    {
      label: 'Entity ID',
      value: sub.entity_id ? <code>{sub.entity_id}</code> : 'none — bundle purged or legacy row',
    },
    { label: 'Bundle hash', value: sub.version ? <code>{sub.version}</code> : '—' },
    {
      label: 'Bundle SHA256',
      value: sub.bundle_sha256 ? <code>{sub.bundle_sha256}</code> : '—',
    },
    { label: 'Bundle status', value: bundleStatusFact(sub) },
    {
      label: 'Entity lifecycle',
      value: d.entity_visibility_status ? (
        <span className="tw:inline-flex tw:flex-wrap tw:items-center tw:gap-x-2">
          <Verdict value={d.entity_visibility_status} />
          {d.entity_visibility_status !== sub.status && (
            <span className="tw:text-muted-foreground">
              Live state; the verdict stays as it was
            </span>
          )}
        </span>
      ) : (
        'entity gone'
      ),
    },
    {
      label: 'Created',
      value: sub.created_at ? <Timestamp value={sub.created_at} /> : null,
    },
  ]
}

export function asideSections(d: StoreSubmissionDetailResponse): DetailSection[] {
  return [
    {
      id: 'subdet-reference',
      title: 'Reference',
      frame: true,
      body: <FactList facts={referenceFacts(d)} />,
    },
  ]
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
            <Version label="Current" current />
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
      cell: (s) => (s.created_at ? <Timestamp value={s.created_at} /> : null),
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
                  value: <Timestamp value={d.sub.updated_at} />,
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
    badges: <Vchip n={d.submission_version_no} />,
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
    badges: (
      <>
        <Vchip n={d.submission_version_no} />
        {ic.manifest && <Verdict value={ic.manifest.status || 'pass'} />}
      </>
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
  { id: 'severity', header: 'Severity', cell: ({ item }) => <Severity value={item.severity} /> },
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
    badges: (
      <>
        <Vchip n={d.submission_version_no} />
        {ic.static_security && <Verdict value={ic.static_security.status || 'pass'} />}
      </>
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
    badges: (
      <>
        <Vchip n={d.submission_version_no} />
        {ic.quality && <Verdict value={ic.quality.status || 'pass'} />}
      </>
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
  { id: 'severity', header: 'Severity', cell: ({ item }) => <Severity value={item.severity} /> },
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
      return (
        <StateView
          state="empty"
          message="The review is still running. Its verdict appears here when it lands."
        />
      )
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
          <AppLink href={`/admin/store/submissions/${llm.reused_from_submission_id}`}>
            {llm.reused_from_submission_id.slice(0, 8)}
          </AppLink>{' '}
          (byte-identical bundle — LLM was not re-called).
        </p>
      )}
    </>
  )
}

function llmReviewSections(d: StoreSubmissionDetailResponse): DetailSection[] {
  const llm = d.sub.llm_findings as LlmFindingsShape | null | undefined
  const findings = indexed(llm?.findings)
  const qualityIssues = indexed(llm?.content_quality?.issues)
  const sections: DetailSection[] = [
    {
      id: 'subdet-llm',
      title: 'LLM security review',
      badges: (
        <>
          <Vchip n={d.submission_version_no} />
          {llm?.risk_level && <Severity value={llm.risk_level} />}
        </>
      ),
      body: llmBody(d.sub),
    },
  ]
  if (!llm || llm.error) return sections
  if (findings.length > 0) {
    sections.push({
      id: 'subdet-llm-findings',
      title: 'Security findings',
      frame: false,
      body: (
        <Records
          rows={findings}
          columns={LLM_FINDING_COLUMNS}
          rowKey={indexKey}
          empty="No security findings."
        />
      ),
    })
  }
  if (qualityIssues.length > 0) {
    sections.push({
      id: 'subdet-llm-quality',
      title: 'Content quality issues',
      frame: false,
      badges: <Verdict value={llm.content_quality?.verdict ?? 'safe'} />,
      body: (
        <Records
          rows={qualityIssues}
          columns={CONTENT_ISSUE_COLUMNS}
          rowKey={indexKey}
          empty="No content quality issues."
        />
      ),
    })
  }
  return sections
}

function otherAttemptsSection(d: StoreSubmissionDetailResponse): DetailSection | null {
  if (d.other_count === 0) return null
  return {
    id: 'subdet-other-attempts',
    title: 'Other attempts',
    body: (
      <AppLink
        href={`/admin/store/submissions?submitter=${encodeURIComponent(d.sub.submitter_id)}`}
      >
        View {d.other_count} other {pluralWord(d.other_count, 'submission')} by{' '}
        {d.sub.submitter_email || d.sub.submitter_id} →
      </AppLink>
    ),
  }
}

export function mainSections(d: StoreSubmissionDetailResponse): DetailSection[] {
  return [
    versionsSection(d),
    overrideHistorySection(d),
    submissionActivitySection(d),
    entityActivitySection(d),
    manifestSection(d),
    staticSecuritySection(d),
    qualitySection(d),
    ...llmReviewSections(d),
    otherAttemptsSection(d),
  ]
    .flat()
    .filter((s): s is DetailSection => s !== null)
}

export function helpNotes(d: StoreSubmissionDetailResponse): ReactNode {
  const items = [deleteScopeHelp(d), overrideAvailabilityHelp(d.sub)].filter(Boolean)
  if (items.length === 0) return null
  return (
    <Note tone="neutral" id="subdet-help">
      {items.map((item, i) => (
        <Fragment key={i}>{item}</Fragment>
      ))}
    </Note>
  )
}
