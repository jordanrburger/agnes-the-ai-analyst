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
// Headers carry no printed caption (`header: ''`) — the legacy card layout
// never had column captions either (each row already labels itself: a
// severity badge, an entity name + type pill, the rule id and message), so a
// literal "Entity / Severity / Finding" caption row would be new visible text
// the structure-parity gate has no legacy counterpart for. `headAriaLabel`
// keeps the column named for assistive tech despite the empty caption.
export const LINT_FINDING_COLUMNS: Column<LintFinding>[] = [
  {
    id: 'entity',
    header: '',
    headAriaLabel: 'Entity',
    cell: (f) => (
      <>
        <span className="lint-entity">{f.entity_name}</span>{' '}
        <span className="lint-type">{f.entity_type}</span>
      </>
    ),
  },
  {
    id: 'severity',
    header: '',
    headAriaLabel: 'Severity',
    cell: (f) => <span className={'lint-sev ' + f.severity}>{f.severity}</span>,
  },
  {
    id: 'finding',
    header: '',
    headAriaLabel: 'Finding',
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

/** Matches `LINT_FINDING_COLUMNS`' own headerless convention — see its
    comment — so the Actions column doesn't reintroduce the same caption
    text the others deliberately leave out. */
export const LINT_ACTIONS_COLUMN = { header: '', headAriaLabel: 'Actions' }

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
