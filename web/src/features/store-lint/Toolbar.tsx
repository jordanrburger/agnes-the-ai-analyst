import type { LintRun } from './types'

/** The header actions block: neither control fits `IndexPage`'s
    `primaryAction` (no `disabled` support, and this page needs two buttons
    plus a status line) or `search` (there's no client-side filter — "show
    dismissed" is a server-side re-fetch) — so it renders through
    `PageHeader`'s `actions` escape hatch, in the same toolbar position the
    Jinja twin used (`{% block toolbar %}`). */
export function LintToolbar({
  auditing,
  onAudit,
  includeDismissed,
  onToggleDismissed,
  lastRun,
}: {
  auditing: boolean
  onAudit: () => void
  includeDismissed: boolean
  onToggleDismissed: () => void
  lastRun: LintRun | null | undefined
}) {
  return (
    <div className="lint-toolbar">
      <button
        className="btn btn-primary"
        id="lint-audit"
        type="button"
        disabled={auditing}
        onClick={onAudit}
      >
        {auditing ? 'Auditing…' : 'Audit now'}
      </button>
      <button className="btn btn-secondary" type="button" onClick={onToggleDismissed}>
        {includeDismissed ? 'Hide dismissed' : 'Show dismissed'}
      </button>
      <span className="lint-runline">
        {lastRun
          ? `Last run: ${lastRun.trigger} · ${lastRun.entities_linted} linted · ${lastRun.findings_count} findings`
          : 'No audit has run yet.'}
      </span>
    </div>
  )
}
