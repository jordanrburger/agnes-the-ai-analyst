import type { Column } from '../../patterns'
import type { IssueQueueRow } from './types'

/** `issue_pages.js::fmtTime` (via `window.AgnesTime`, loaded only on the
    Jinja twin) has no equivalent in the SPA bundle — `toLocaleString()` with
    the same raw-string fallback on a parse failure, as the other migrated
    pages already do (see `features/studio-suggestions/columns.tsx`). */
export function fmtTime(t: string | null | undefined): string {
  if (!t) return ''
  try {
    return new Date(t).toLocaleString()
  } catch {
    return t
  }
}

/** The identifier a reporter can quote — `issue_pages.js::issueRef`. The
    tracker's own key once a send has landed, `#<number>` otherwise; never a
    placeholder in between. */
export function issueRef(row: IssueQueueRow): string {
  return row.external_key || '#' + row.number
}

/** `?report=<ref>` is the deep-link `issue_pages.js` reads (`REPORT_PARAM`)
    to open its detail drawer on load. This route stays `spa: false`
    (web/spa-routes.json), so `/admin/issues` itself is still the Jinja
    page — there is no `/_legacy` twin, because a page only grows one once
    it is flipped to `spa: true`. The drawer is out of scope for this list
    page, so a title click is a plain link to that same URL rather than an
    in-page drawer. */
export function issueDetailHref(row: IssueQueueRow): string {
  return '/admin/issues?report=' + encodeURIComponent(issueRef(row))
}

function statusBadge(row: IssueQueueRow) {
  const label =
    row.status === 'resolved'
      ? 'Resolved'
      : row.status === 'awaiting_customer'
        ? 'Waiting on reporter'
        : 'Open'
  const accent =
    row.status === 'resolved' ? 'success' : row.status === 'awaiting_customer' ? 'info' : 'warn'
  return (
    <>
      <span className={'badge badge--' + accent}>{label}</span>
      {row.external_error && (
        <span className="badge badge--danger" title={row.external_error}>
          Parked
        </span>
      )}
    </>
  )
}

/** ID / Title / Reporter / (Category) / Status / Updated / Created — the
    same columns and order as `admin_issues.html`'s `<thead>` /
    `issue_pages.js::renderRow`. Reporter and the "Parked" badge are
    admin-only in the legacy page too, so unconditional here (this page is
    admin-only end to end). Category is included only when the caller passes
    `showCategory` (mirrors `support_tracker_categorizes`). */
export function issueColumns(showCategory: boolean): Column<IssueQueueRow>[] {
  const columns: Column<IssueQueueRow>[] = [
    { id: 'id', header: 'ID', cell: (r) => issueRef(r) },
    {
      id: 'title',
      header: 'Title',
      className: 'iss-title-cell',
      cell: (r) => <a href={issueDetailHref(r)}>{r.title || ''}</a>,
    },
    {
      id: 'reporter',
      header: 'Reporter',
      className: 'iss-reporter-cell',
      cell: (r) => r.created_by_email || r.created_by || '—',
    },
  ]
  if (showCategory) {
    columns.push({ id: 'category', header: 'Category', cell: (r) => r.external_category || '' })
  }
  columns.push(
    { id: 'status', header: 'Status', cell: statusBadge },
    { id: 'updated', header: 'Updated', cell: (r) => fmtTime(r.last_activity_at || r.created_at) },
    { id: 'created', header: 'Created', cell: (r) => fmtTime(r.created_at) },
  )
  return columns
}
