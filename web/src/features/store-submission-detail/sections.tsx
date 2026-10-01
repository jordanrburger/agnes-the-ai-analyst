import type { ReactNode } from 'react'
import type { DetailSection } from '../../patterns'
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

function MetaRow({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <dt>{label}</dt>
      <dd>{children}</dd>
    </div>
  )
}

function badgeTone(
  value: string | null | undefined,
): 'success' | 'warn' | 'danger' | 'info' | undefined {
  if (!value) return undefined
  const v = value.toLowerCase()
  if (['pass', 'safe', 'low', 'approved'].includes(v)) return 'success'
  if (['warn', 'medium', 'pending_inline', 'pending_llm'].includes(v)) return 'warn'
  if (['fail', 'high', 'critical', 'blocked_inline', 'blocked_llm', 'review_error'].includes(v))
    return 'danger'
  if (v === 'overridden') return 'info'
  return undefined
}

function Badge({
  value,
  label,
  className,
}: {
  value: string
  label?: ReactNode
  className?: string
}) {
  const tone = badgeTone(value)
  const pulse = value === 'pending_inline' || value === 'pending_llm'
  return (
    <span
      className={['badge', tone && `badge--${tone}`, pulse && 'subdet-pulse', className]
        .filter(Boolean)
        .join(' ')}
    >
      {label ?? value}
    </span>
  )
}

function Vchip({ n }: { n?: number | null }) {
  if (!n) return null
  return <Badge value="approved" label={`v${n}`} className="subdet-chip" />
}

function RelativeTime({ iso }: { iso: string | null | undefined }) {
  const now = useNow(10000)
  if (!iso) return null
  return <span className="subdet-relative">{relativeTime(iso, now)}</span>
}

function Timeline({ rows }: { rows: StoreSubmissionAuditRow[] }) {
  return (
    <ul className="subdet-timeline">
      {rows.map((row) => {
        const params = (row.params ?? {}) as Record<string, unknown>
        return (
          <li key={row.id ?? `${row.action}-${row.timestamp ?? ''}`}>
            <span className="subdet-ts">
              {row.timestamp && <time dateTime={row.timestamp}>{fmtUtc(row.timestamp)}</time>}
            </span>
            <span>
              <span className="subdet-action">{row.action}</span>
              {typeof params.version_no !== 'undefined' && (
                <Badge
                  value="approved"
                  label={`v${String(params.version_no)}`}
                  className="subdet-chip"
                />
              )}
              {row.actor_email && <span className="subdet-actor"> · {row.actor_email}</span>}
              {typeof params.outcome === 'string' && (
                <span className="subdet-actor"> · → {params.outcome}</span>
              )}
              {typeof params.risk_level === 'string' && (
                <span className="subdet-actor"> · risk={params.risk_level}</span>
              )}
              {typeof params.reason === 'string' && (
                <span className="subdet-actor"> · "{params.reason.slice(0, 80)}"</span>
              )}
              {typeof params.renamed_to === 'string' && (
                <span className="subdet-actor"> · → {params.renamed_to}</span>
              )}
              {typeof params.restored_from_version_no !== 'undefined' && (
                <span className="subdet-actor">
                  {' '}
                  · from v{String(params.restored_from_version_no)}
                </span>
              )}
            </span>
            <RelativeTime iso={row.timestamp} />
          </li>
        )
      })}
    </ul>
  )
}

function deleteScopeHelp(d: StoreSubmissionDetailResponse): ReactNode {
  if (d.submission_delete_scope === 'gone') {
    return (
      <p className="subdet-help">
        This item is already deleted — there is nothing left to remove. The submission record is
        kept on purpose: its verdict, size and hash stay readable under the <strong>Deleted</strong>{' '}
        filter.
      </p>
    )
  }
  if (d.submission_delete_scope === 'elsewhere') {
    const type = d.sub.type || 'item'
    return (
      <p className="subdet-help">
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
      <p className="subdet-help">
        Already approved — no override needed. Use <strong>Rescan</strong> to re-evaluate against
        current rules; it may flip the verdict.
      </p>
    )
  }
  if (sub.status === 'overridden') {
    return (
      <p className="subdet-help">
        Already admin-overridden. Rescan to clear the override and re-evaluate.
      </p>
    )
  }
  if (['blocked_inline', 'blocked_llm', 'review_error'].includes(sub.status) && !sub.entity_id) {
    return (
      <p className="subdet-help">
        No override available — inline-blocked submissions are rolled back at upload time, so
        there's no bundle to publish. Submitter must fix and re-upload.
      </p>
    )
  }
  return null
}

function overviewSection(d: StoreSubmissionDetailResponse): DetailSection {
  const sub = d.sub
  return {
    id: 'subdet-overview',
    title: 'Overview',
    body: (
      <>
        <dl className="subdet-meta">
          <MetaRow label="Status (verdict)">
            <Badge value={sub.status} />
          </MetaRow>
          <MetaRow label="Entity lifecycle">
            {d.entity_visibility_status ? (
              <>
                <Badge value={d.entity_visibility_status} />
                {d.entity_visibility_status !== sub.status && (
                  <span className="subdet-note-inline">live state — verdict immutable</span>
                )}
              </>
            ) : (
              <span className="subdet-empty">entity gone</span>
            )}
          </MetaRow>
          <MetaRow label="Version">
            {d.submission_version_no ? (
              <>
                <strong>v{d.submission_version_no}</strong>
                {d.entity_version_no && d.entity_version_no === d.submission_version_no ? (
                  <Badge value="approved" label="current" className="subdet-chip" />
                ) : d.entity_version_no ? (
                  <span className="subdet-note-inline">
                    superseded — current is v{d.entity_version_no}
                  </span>
                ) : null}
              </>
            ) : (
              <span className="subdet-empty">— (legacy or hash not in history)</span>
            )}
          </MetaRow>
          <MetaRow label="Bundle hash">
            {sub.version ? (
              <code className="subdet-code">{sub.version}</code>
            ) : (
              <span className="subdet-empty">—</span>
            )}
          </MetaRow>
          <MetaRow label="Submitter">
            <a href={`/admin/store/submissions?submitter=${encodeURIComponent(sub.submitter_id)}`}>
              {sub.submitter_email || sub.submitter_id}
            </a>
          </MetaRow>
          <MetaRow label="Created">
            {sub.created_at && <time dateTime={sub.created_at}>{fmtUtc(sub.created_at)}</time>}
          </MetaRow>
          <MetaRow label="Last update">
            {sub.updated_at && (
              <>
                <time dateTime={sub.updated_at}>{fmtUtc(sub.updated_at)}</time>
                <RelativeTime iso={sub.updated_at} />
              </>
            )}
          </MetaRow>
          <MetaRow label="Reviewed by model">
            {sub.reviewed_by_model ? (
              <code className="subdet-code">{sub.reviewed_by_model}</code>
            ) : sub.status === 'pending_llm' || sub.status === 'pending_inline' ? (
              <span className="subdet-empty">⟳ in flight</span>
            ) : sub.status === 'blocked_inline' ? (
              <span className="subdet-empty">— (inline-blocked, LLM skipped)</span>
            ) : sub.status === 'approved' ? (
              <span className="subdet-empty">— (guardrails disabled or no API key)</span>
            ) : (
              <span className="subdet-empty">—</span>
            )}
          </MetaRow>
          <MetaRow label="Entity ID">
            {sub.entity_id ? (
              <code className="subdet-code">{sub.entity_id}</code>
            ) : (
              <span className="subdet-empty">none — bundle purged or legacy row</span>
            )}
          </MetaRow>
          <MetaRow label="Bundle size">{fmtSize(sub.file_size)}</MetaRow>
          <MetaRow label="Bundle SHA256">
            {sub.bundle_sha256 ? (
              <code className="subdet-sha">{sub.bundle_sha256}</code>
            ) : (
              <span className="subdet-empty">—</span>
            )}
          </MetaRow>
          <MetaRow label="Bundle status">
            {sub.bundle_purged_at ? (
              <>
                <Badge value="blocked_inline" label="purged" />
                <span className="subdet-note-inline">
                  on <time dateTime={sub.bundle_purged_at}>{fmtUtc(sub.bundle_purged_at)}</time>
                </span>
              </>
            ) : sub.entity_id ? (
              <Badge value="approved" label="on disk" />
            ) : (
              <span className="subdet-empty">no bundle (legacy row)</span>
            )}
          </MetaRow>
        </dl>
        {deleteScopeHelp(d)}
        {overrideAvailabilityHelp(sub)}
      </>
    ),
  }
}

function versionsSection(d: StoreSubmissionDetailResponse): DetailSection | null {
  if (d.sibling_submissions.length <= 1) return null
  return {
    id: 'subdet-versions',
    title: `Submissions for this entity (${d.sibling_submissions.length})`,
    body: (
      <table className="data-table">
        <thead>
          <tr>
            <th>v#</th>
            <th>Status</th>
            <th>Hash</th>
            <th>Reviewed by</th>
            <th>Created</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          {d.sibling_submissions.map((s) => (
            <tr key={s.id} className={s.is_current ? 'subdet-current-row' : undefined}>
              <td>
                {s.version_no ? (
                  <strong>v{s.version_no}</strong>
                ) : (
                  <span className="subdet-empty">—</span>
                )}
                {s.version_no && s.version_no === d.entity_version_no && (
                  <Badge value="approved" label="current" className="subdet-chip" />
                )}
              </td>
              <td>{s.status ? <Badge value={s.status} /> : '—'}</td>
              <td>
                <code>{(s.version || '').slice(0, 12)}</code>
              </td>
              <td className="subdet-dim">{s.reviewed_by_model || '—'}</td>
              <td className="subdet-dim">
                {s.created_at && <time dateTime={s.created_at}>{fmtUtc(s.created_at)}</time>}
              </td>
              <td>
                {s.is_current ? (
                  <span className="subdet-empty">viewing</span>
                ) : (
                  <a href={`/admin/store/submissions/${s.id}`}>Open →</a>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    ),
  }
}

function overrideHistorySection(d: StoreSubmissionDetailResponse): DetailSection | null {
  if (!d.sub.override_by) return null
  return {
    id: 'subdet-override',
    title: 'Override',
    body: (
      <div className="subdet-override-block">
        Overridden by <strong>{d.override_email || d.sub.override_by}</strong>
        {d.sub.updated_at && (
          <>
            {' '}
            on <time dateTime={d.sub.updated_at}>{fmtUtc(d.sub.updated_at)}</time>
          </>
        )}
        .
        {d.sub.override_reason && (
          <>
            <br />
            <em>Reason:</em> {d.sub.override_reason}
          </>
        )}
      </div>
    ),
  }
}

function submissionActivitySection(d: StoreSubmissionDetailResponse): DetailSection | null {
  if (d.submission_audit_rows.length === 0) return null
  return {
    id: 'subdet-activity',
    title: 'Activity timeline',
    meta: <Vchip n={d.submission_version_no} />,
    body: (
      <>
        <p className="subdet-help">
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
        <p className="subdet-help">
          Entity-wide events that apply to every version of this entity — creation, archive, install
          / uninstall, hard delete. Same content shows on every submission for this entity by
          design.
        </p>
        <Timeline rows={d.entity_audit_rows} />
      </>
    ),
  }
}

function manifestSection(d: StoreSubmissionDetailResponse): DetailSection {
  const ic = (d.sub.inline_checks ?? {}) as InlineChecksShape
  return {
    id: 'subdet-manifest',
    title: 'Manifest check',
    meta: (
      <>
        <Vchip n={d.submission_version_no} />
        {ic.manifest && <Badge value={ic.manifest.status || 'pass'} />}
      </>
    ),
    body:
      ic.manifest?.issues && ic.manifest.issues.length > 0 ? (
        <ul className="subdet-issues">
          {ic.manifest.issues.map((issue, i) => (
            <li key={i}>
              <code>{issue}</code>
            </li>
          ))}
        </ul>
      ) : (
        <div className="subdet-empty">No manifest issues.</div>
      ),
  }
}

function staticSecuritySection(d: StoreSubmissionDetailResponse): DetailSection {
  const ic = (d.sub.inline_checks ?? {}) as InlineChecksShape
  return {
    id: 'subdet-security',
    title: 'Static security scan',
    meta: (
      <>
        <Vchip n={d.submission_version_no} />
        {ic.static_security && <Badge value={ic.static_security.status || 'pass'} />}
      </>
    ),
    body:
      ic.static_security?.findings && ic.static_security.findings.length > 0 ? (
        <table className="data-table">
          <thead>
            <tr>
              <th>Severity</th>
              <th>Category</th>
              <th>File:line</th>
              <th>Reason</th>
              <th>Snippet</th>
            </tr>
          </thead>
          <tbody>
            {ic.static_security.findings.map((f, i) => (
              <tr key={i}>
                <td>
                  <Badge value={f.severity} />
                </td>
                <td>{f.category}</td>
                <td>
                  <code>
                    {f.file}:{f.line}
                  </code>
                </td>
                <td>{f.reason}</td>
                <td>
                  <code>{f.snippet}</code>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <div className="subdet-empty">No security findings.</div>
      ),
  }
}

function qualitySection(d: StoreSubmissionDetailResponse): DetailSection {
  const ic = (d.sub.inline_checks ?? {}) as InlineChecksShape
  return {
    id: 'subdet-quality',
    title: 'Quality + templating',
    meta: (
      <>
        <Vchip n={d.submission_version_no} />
        {ic.quality && <Badge value={ic.quality.status || 'pass'} />}
      </>
    ),
    body: ic.quality ? (
      <>
        <div className="subdet-subtle">
          Template placeholders found: <strong>{ic.quality.template_placeholders ?? 0}</strong>
        </div>
        {ic.quality.issues && ic.quality.issues.length > 0 && (
          <ul className="subdet-issues">
            {ic.quality.issues.map((issue, i) => (
              <li key={i}>
                <code>{issue}</code>
              </li>
            ))}
          </ul>
        )}
        {ic.quality.template_recommendation && (
          <div className="subdet-recommendation">{ic.quality.template_recommendation}</div>
        )}
      </>
    ) : (
      <div className="subdet-empty">No quality data.</div>
    ),
  }
}

function llmReviewSection(d: StoreSubmissionDetailResponse): DetailSection {
  const sub = d.sub
  const llm = sub.llm_findings as LlmFindingsShape | null | undefined
  const hasFindings = Boolean(llm?.findings && llm.findings.length > 0)
  const hasQualityIssues = Boolean(
    llm?.content_quality?.issues && llm.content_quality.issues.length > 0,
  )
  return {
    id: 'subdet-llm',
    title: 'LLM security review',
    meta: (
      <>
        <Vchip n={d.submission_version_no} />
        {llm?.risk_level && <Badge value={llm.risk_level} />}
      </>
    ),
    body: llm ? (
      llm.error ? (
        <div className="subdet-error">
          <strong>Error:</strong> {llm.error}
        </div>
      ) : (
        <>
          {llm.summary && <p className="subdet-summary">{llm.summary}</p>}
          {hasFindings && (
            <>
              <h3 className="subdet-subhead">Security findings</h3>
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Severity</th>
                    <th>Category</th>
                    <th>File</th>
                    <th>Explanation</th>
                    <th>Fix hint</th>
                  </tr>
                </thead>
                <tbody>
                  {llm.findings!.map((f, i) => (
                    <tr key={i}>
                      <td>
                        <Badge value={f.severity} />
                      </td>
                      <td>{f.category}</td>
                      <td>
                        <code>{f.file}</code>
                      </td>
                      <td>{f.explanation}</td>
                      <td>{f.fix_hint || ''}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          )}
          {hasQualityIssues && (
            <>
              <h3 className="subdet-subhead">
                Content quality issues
                <Badge
                  value={llm!.content_quality!.verdict === 'fail' ? 'fail' : 'safe'}
                  label={llm!.content_quality!.verdict}
                />
              </h3>
              <table className="data-table">
                <thead>
                  <tr>
                    <th>File</th>
                    <th>Field</th>
                    <th>Issue</th>
                    <th>Suggested rewrite</th>
                  </tr>
                </thead>
                <tbody>
                  {llm!.content_quality!.issues!.map((issue, i) => (
                    <tr key={i}>
                      <td>
                        <code>{issue.file}</code>
                      </td>
                      <td>
                        <code>{issue.field}</code>
                      </td>
                      <td>{issue.issue}</td>
                      <td>{issue.hint || ''}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          )}
          {!hasFindings &&
            !hasQualityIssues &&
            (sub.status === 'blocked_llm' || sub.status === 'review_error' ? (
              <div className="subdet-error">
                <strong>Blocked but no findings recorded.</strong> This is usually a transient LLM
                non-determinism: the reviewer returned a fail verdict without enumerating the
                offending items. Click <em>Rescan</em> to re-run the pipeline, or <em>Override</em>{' '}
                with a written reason if you've verified the bundle offline.
              </div>
            ) : (
              <div className="subdet-empty">No findings — model verdict was clean.</div>
            ))}
          {llm.reused_from_submission_id && (
            <div className="subdet-empty subdet-reused">
              ✓ Verdict reused from prior approved submission{' '}
              <a href={`/admin/store/submissions/${llm.reused_from_submission_id}`}>
                {llm.reused_from_submission_id.slice(0, 8)}
              </a>{' '}
              (byte-identical bundle — LLM was not re-called).
            </div>
          )}
        </>
      )
    ) : sub.status === 'pending_inline' || sub.status === 'pending_llm' ? (
      <div className="subdet-empty">Review still in progress…</div>
    ) : (
      <div className="subdet-empty">No LLM verdict (review skipped or not yet run).</div>
    ),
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
