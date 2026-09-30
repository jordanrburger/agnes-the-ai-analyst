import type { Column } from '../../patterns'
import type { AuthoringSuggestion } from './types'

/** `studio_suggestions.js`'s own `fmtTime` — `toLocaleString()` on a parse
    failure falls back to the raw string, never throws. */
export function fmtTime(t: string | null | undefined): string {
  if (!t) return ''
  try {
    return new Date(t).toLocaleString()
  } catch {
    return t
  }
}

// One wide "details" column carrying the legacy card's domain badge, meta
// line and payload block — composed from IndexBody's arbitrary-cell escape
// hatch rather than a bespoke card grid, since this route ships unflipped
// (`spa: false`) and owes no pixel parity to its Jinja twin.
export const SUGGESTION_COLUMNS: Column<AuthoringSuggestion>[] = [
  {
    id: 'domain',
    header: 'Domain',
    cell: (s) => <span className="sug-domain">{s.domain}</span>,
  },
  {
    id: 'suggestion',
    header: 'Suggestion',
    cell: (s) => (
      <div>
        <div className="sug-meta">
          {s.created_by || ''} · {fmtTime(s.created_at)}
        </div>
        <pre className="sug-payload">{JSON.stringify(s.payload, null, 2)}</pre>
      </div>
    ),
  },
]

export function suggestionRowActions(
  s: AuthoringSuggestion,
  onApprove: (s: AuthoringSuggestion) => void,
  onReject: (s: AuthoringSuggestion) => void,
  approving: boolean,
  rejecting: boolean,
) {
  if (s.status !== 'pending') {
    return (
      <div className="sug-status">
        {s.status}
        {s.resolved_by ? ` by ${s.resolved_by}` : ''}
      </div>
    )
  }
  return (
    <div className="sug-actions">
      <button
        className="icon-btn primary"
        type="button"
        disabled={approving || rejecting}
        onClick={() => onApprove(s)}
      >
        Approve
      </button>
      <button
        className="icon-btn"
        type="button"
        disabled={approving || rejecting}
        onClick={() => onReject(s)}
      >
        Reject
      </button>
    </div>
  )
}
