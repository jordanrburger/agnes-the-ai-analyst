import type { Column } from '../../patterns'
import { ACTIONS, DOMAIN, HEAD, META, META_END, PAYLOAD, STATUS } from './styles'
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

// Table view: a Domain column and one wide Suggestion column carrying the
// legacy card's meta line and payload block. The Cards view
// (`suggestionCard`) lays the same three pieces out as the legacy card does.
export const SUGGESTION_COLUMNS: Column<AuthoringSuggestion>[] = [
  {
    id: 'domain',
    header: 'Domain',
    cell: (s) => (
      <span className="sug-domain" style={DOMAIN}>
        {s.domain}
      </span>
    ),
  },
  {
    id: 'suggestion',
    header: 'Suggestion',
    cell: (s) => (
      <div>
        <div className="sug-meta" style={META}>
          {s.created_by || ''} · {fmtTime(s.created_at)}
        </div>
        <pre className="sug-payload" style={PAYLOAD}>
          {JSON.stringify(s.payload, null, 2)}
        </pre>
      </div>
    ),
  },
]

/** One suggestion in the Cards view — the legacy `.sug-card`'s head (domain
    badge, meta line pushed right) and payload block; the actions come from
    `suggestionRowActions` in the card footer. */
export function suggestionCard(s: AuthoringSuggestion) {
  return (
    <>
      <div className="sug-head" style={HEAD}>
        <span className="sug-domain" style={DOMAIN}>
          {s.domain}
        </span>
        <span className="sug-meta" style={META_END}>
          {s.created_by || ''} · {fmtTime(s.created_at)}
        </span>
      </div>
      <pre className="sug-payload" style={PAYLOAD}>
        {JSON.stringify(s.payload, null, 2)}
      </pre>
    </>
  )
}

export function suggestionRowActions(
  s: AuthoringSuggestion,
  onApprove: (s: AuthoringSuggestion) => void,
  onReject: (s: AuthoringSuggestion) => void,
  approving: boolean,
  rejecting: boolean,
) {
  if (s.status !== 'pending') {
    return (
      <div className="sug-status" style={STATUS}>
        {s.status}
        {s.resolved_by ? ` by ${s.resolved_by}` : ''}
      </div>
    )
  }
  return (
    <div className="sug-actions" style={ACTIONS}>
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
