import { useRouterState } from '@tanstack/react-router'
import { AppLink } from './AppLink'

export interface PagerProps {
  label: string
  page: number
  totalPages: number
  param?: string
  previousLabel?: string
  nextLabel?: string
}

export function Pager({
  label,
  page,
  totalPages,
  param = 'page',
  previousLabel = '← Previous',
  nextLabel = 'Next →',
}: PagerProps) {
  const location = useRouterState({ select: (state) => state.location })
  const last = Math.trunc(totalPages) || 0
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
        Page {current} of {last}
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
