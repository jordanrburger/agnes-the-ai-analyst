import { ExclusiveFacetFilter, type ExclusiveFacet } from '../../patterns'

// Same chip tokens as the legacy `.subs-status-chips` row
// (admin_store_submissions.html) — comma-joined verdict groups, passed
// straight through to `?status=`.
const STATUS_FACET: ExclusiveFacet = {
  key: 'status',
  label: 'Filter by status',
  options: [
    { value: '', label: 'All' },
    { value: 'pending_llm,pending_inline', label: 'Pending' },
    { value: 'blocked_inline,blocked_llm,review_error', label: 'Needs review' },
    { value: 'approved', label: 'Approved' },
    { value: 'overridden', label: 'Overridden' },
    { value: 'archived', label: 'Archived' },
    { value: 'deleted', label: 'Deleted' },
  ],
  defaultValue: '',
}

const TYPE_FACET: ExclusiveFacet = {
  key: 'type',
  label: 'Filter by type',
  options: [
    { value: '', label: 'All' },
    { value: 'skill', label: 'Skill' },
    { value: 'agent', label: 'Agent' },
    { value: 'plugin', label: 'Plugin' },
  ],
  defaultValue: '',
}

export interface FilterBarProps {
  status: string
  onStatusChange: (v: string) => void
  type: string
  onTypeChange: (v: string) => void
  name: string
  onNameChange: (v: string) => void
  version: string
  onVersionChange: (v: string) => void
  submitter: string
  submitterLabel?: string
  onClearSubmitter: () => void
}

/** The queue's filter toolbar — two `ExclusiveFacetFilter`s (status, type),
    name/version substring inputs and a submitter-clear chip, composed as
    page-local pieces in `IndexPage`'s `filter` slot rather than a new
    pattern: each element here is already a slot the archetype exposes. */
export function SubmissionsFilterBar({
  status,
  onStatusChange,
  type,
  onTypeChange,
  name,
  onNameChange,
  version,
  onVersionChange,
  submitter,
  submitterLabel,
  onClearSubmitter,
}: FilterBarProps) {
  return (
    <div className="subs-filterbar">
      <ExclusiveFacetFilter facet={STATUS_FACET} value={status} onChange={onStatusChange} />
      <ExclusiveFacetFilter facet={TYPE_FACET} value={type} onChange={onTypeChange} />
      <input
        type="text"
        aria-label="Name contains"
        placeholder="Name contains"
        value={name}
        onChange={(e) => onNameChange(e.target.value)}
      />
      <input
        type="text"
        aria-label="Version contains"
        placeholder="Version contains"
        value={version}
        onChange={(e) => onVersionChange(e.target.value)}
      />
      {submitter && (
        <div className="subs-filter-chip">
          Submitter: <strong>{submitterLabel || submitter}</strong>
          <button type="button" className="subs-sort" onClick={onClearSubmitter}>
            ✕ clear
          </button>
        </div>
      )}
    </div>
  )
}
