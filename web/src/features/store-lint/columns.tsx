import { AppLink } from '../../patterns/AppLink'
import type { Column } from '../../patterns'
import type { LintFinding } from './types'

/** The key one dismiss-in-flight write is tracked under — a finding is
    identified by its (entity_id, rule_id) pair, same as the API's dismiss
    body, not by its own `id` (a fresh audit run mints a new finding id for
    the same rule). */
export const dismissTarget = (f: Pick<LintFinding, 'entity_id' | 'rule_id'>): string =>
  f.entity_id + ':' + f.rule_id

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
          <AppLink className="lint-doc" href={f.doc_url}>
            Guideline →
          </AppLink>
        )}
      </div>
    ),
  },
]

export const LINT_ACTIONS_COLUMN = { headClassName: 'num lint-th' }

export function lintFindingRowActions(
  f: LintFinding,
  onDismiss: (f: LintFinding) => void,
  pending: boolean,
  dismissed = false,
) {
  return (
    <button
      className="btn btn-secondary lint-dismiss"
      type="button"
      data-entity={f.entity_id}
      data-rule={f.rule_id}
      disabled={pending || dismissed}
      title={dismissed ? 'Already dismissed' : undefined}
      onClick={() => onDismiss(f)}
    >
      {dismissed ? 'Dismissed' : 'Dismiss'}
    </button>
  )
}
