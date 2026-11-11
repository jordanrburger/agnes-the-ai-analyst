import { useRouterState } from '@tanstack/react-router'
import { AppLink } from './AppLink'
import { formatNumber } from './numberFormat'

export interface PagerRange {
  total: number
  pageSize: number
  noun?: string
  reachable?: number
}

export type PagerProps = {
  label: string
  page: number
  param?: string
  previousLabel?: string
  nextLabel?: string
} & ({ totalPages: number; range?: never } | { range: PagerRange; totalPages?: never })

function rangeText(range: PagerRange, pageSize: number, page: number): string {
  const first = (page - 1) * pageSize + 1
  const last = Math.min(page * pageSize, range.total)
  const noun = range.noun ? ` ${range.noun}` : ''
  return `${formatNumber(first)}–${formatNumber(last)} of ${formatNumber(range.total)}${noun}`
}

export function Pager({
  label,
  page,
  totalPages,
  range,
  param = 'page',
  previousLabel = '← Previous',
  nextLabel = 'Next →',
}: PagerProps) {
  const location = useRouterState({ select: (state) => state.location })
  const pageSize = Math.max(1, range?.pageSize ?? 1)
  const pages = range
    ? Math.ceil(Math.min(range.total, range.reachable ?? range.total) / pageSize)
    : totalPages
  const last = Math.trunc(pages ?? 0) || 0
  if (last <= 1) return null
  const current = Math.min(Math.max(Math.trunc(page) || 1, 1), last)

  const hrefFor = (target: number) => {
    const params = new URLSearchParams(location.searchStr)
    if (target <= 1) params.delete(param)
    else params.set(param, String(target))
    const query = params.toString()
    return `${location.pathname}${query ? `?${query}` : ''}${location.hash ? `#${location.hash}` : ''}`
  }

  return (
    <nav className="pager" aria-label={label}>
      <span className="pager__side">
        {current > 1 && (
          <AppLink href={hrefFor(current - 1)} className="pager__link">
            {previousLabel}
          </AppLink>
        )}
      </span>
      <span className="pager__status">
        {range ? rangeText(range, pageSize, current) : `Page ${current} of ${last}`}
      </span>
      <span className="pager__side pager__side--next">
        {current < last && (
          <AppLink href={hrefFor(current + 1)} className="pager__link">
            {nextLabel}
          </AppLink>
        )}
      </span>
    </nav>
  )
}
