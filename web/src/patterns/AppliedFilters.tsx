import type { ReactNode } from 'react'

export interface AppliedFiltersProps {
  chips: ReactNode
  hasChips: boolean
  note?: string | null
  end?: ReactNode
  label?: string
}

export function AppliedFilters({
  chips,
  hasChips,
  note,
  end,
  label = 'Applied filters',
}: AppliedFiltersProps) {
  if (!hasChips && !end) return null
  return (
    <div className="applied-filters" role="group" aria-label={label}>
      <div className="applied-filters__chips">
        {hasChips ? chips : note ? <span className="applied-filters__note">{note}</span> : null}
      </div>
      {end ? <div className="applied-filters__end">{end}</div> : null}
    </div>
  )
}
