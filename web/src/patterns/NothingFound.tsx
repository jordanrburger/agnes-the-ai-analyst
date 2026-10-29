import { Button } from '@keboola/design'
import type { ReactNode } from 'react'
import { StateView } from './StateView'

export interface NothingFoundRelax {
  label: string
  total: number
  onRelax: () => void
}

export interface NothingFoundProps {
  term?: string
  filtered: boolean
  where?: string
  filtersLead?: string
  tail?: string
  relax?: NothingFoundRelax
  onClear?: () => void
  more?: ReactNode
}

export function nothingFoundText({
  term,
  filtered,
  where,
  filtersLead,
  tail,
}: Pick<NothingFoundProps, 'term' | 'filtered' | 'where' | 'filtersLead' | 'tail'>): ReactNode {
  const shown = term?.trim() ?? ''
  const query = <bdi>{shown}</bdi>
  const lead = shown ? (
    filtered ? (
      <>Nothing matches “{query}” with these filters</>
    ) : (
      <>Nothing matches “{query}”</>
    )
  ) : (
    (filtersLead ?? 'Nothing matches these filters')
  )
  return (
    <>
      {lead}
      {where ? ` ${where}` : ''}.{tail ? ` ${tail}` : ''}
    </>
  )
}

export function clearLabel(searched: boolean, filtered: boolean): string {
  if (searched && filtered) return 'Clear search and filters'
  return searched ? 'Clear search' : 'Clear filters'
}

export function NothingFound(props: NothingFoundProps) {
  const { term, filtered, relax, onClear, more } = props
  const searched = Boolean(term?.trim())
  const clear = !relax && onClear && (searched || filtered)
  const action =
    relax || clear || more ? (
      <span className="index-nothing__actions">
        {relax ? (
          <Button type="button" variant="primary" size="small" onClick={relax.onRelax}>
            Remove {relax.label} — shows {relax.total}
          </Button>
        ) : null}
        {clear ? (
          <Button type="button" variant="secondary" size="small" onClick={onClear}>
            {clearLabel(searched, filtered)}
          </Button>
        ) : null}
        {more}
      </span>
    ) : undefined
  return <StateView state="nothing_found" message={nothingFoundText(props)} action={action} />
}
