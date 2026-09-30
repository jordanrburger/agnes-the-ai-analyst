import type { Column } from '../../patterns'
import type { LintFinding } from './types'

/** The key one dismiss-in-flight write is tracked under — a finding is
    identified by its (entity_id, rule_id) pair, same as the API's dismiss
    body, not by its own `id` (a fresh audit run mints a new finding id for
    the same rule). */
export const dismissTarget = (f: Pick<LintFinding, 'entity_id' | 'rule_id'>): string =>
  f.entity_id + ':' + f.rule_id

// One row per finding — the legacy page groups findings under a per-entity
// card, but that grouping is an open-ended "however many entities have
// findings" shape IndexSection isn't for (it's for a small fixed set of row
// kinds); flattening keeps every column (entity, severity, rule, message,
// doc link, dismiss) in one IndexPage table instead. Classes below are the
// legacy ones (app/web/static/css/admin_store_lint.css) so the flattened
// table still wears the same styling as the card layout did.
//
// The legacy card layout had no column captions (each card labels itself),
// but a flattened table with a blank header row reads as broken, so the
// React table prints them. The structure-parity gate masks this page's
// `thead` (web/gates/pages.json) — the one record the twins differ on — and
// `lint-th` (admin_store_lint.css) keeps the new captions above AA contrast.
export const LINT_FINDING_COLUMNS: Column<LintFinding>[] = [
  {
    id: 'entity',
    header: 'Entity',
    headClassName: 'lint-th',
    cell: (f) => (
      <>
        <span className="lint-entity">{f.entity_name}</span>{' '}
        <span className="lint-type">{f.entity_type}</span>
      </>
    ),
  },
  {
    id: 'severity',
    header: 'Severity',
    headClassName: 'lint-th',
    cell: (f) => <span className={'lint-sev ' + f.severity}>{f.severity}</span>,
  },
  {
    id: 'finding',
    header: 'Finding',
    headClassName: 'lint-th',
    cell: (f) => (
      <div className="lint-body">
        <div className="lint-rule">{f.rule_id}</div>
        <div className="lint-msg">{f.message}</div>
        {f.doc_url && (
          <a className="lint-doc" href={f.doc_url}>
            Guideline →
          </a>
        )}
      </div>
    ),
  },
]

export const LINT_ACTIONS_COLUMN = { header: 'Actions', headClassName: 'num lint-th' }

export function lintFindingRowActions(
  f: LintFinding,
  onDismiss: (f: LintFinding) => void,
  disabled: boolean,
  dismissed = false,
) {
  return (
    <button
      className="btn btn-secondary lint-dismiss"
      type="button"
      data-entity={f.entity_id}
      data-rule={f.rule_id}
      disabled={disabled || dismissed}
      onClick={() => onDismiss(f)}
    >
      {dismissed ? 'Dismissed' : 'Dismiss'}
    </button>
  )
}
