import type { ReactNode } from 'react'
import { AppLink } from './AppLink'

export interface TitleCellProps {
  href?: string
  title: ReactNode
  badge?: ReactNode
  after?: ReactNode
  description?: string | null
}

export function TitleCell({ href, title, badge, after, description }: TitleCellProps) {
  const text = description?.trim() ?? ''
  return (
    <span className="title-cell">
      <span className="title-cell__head">
        {badge}
        <span className="title-cell__title">
          {href ? (
            <AppLink href={href} className="title-cell__link">
              {title}
            </AppLink>
          ) : (
            <span className="title-cell__plain">{title}</span>
          )}
          {after && (
            <>
              {' '}
              <span className="title-cell__after">{after}</span>
            </>
          )}
        </span>
      </span>
      {text && (
        <span className="title-cell__desc" title={text}>
          {text}
        </span>
      )}
    </span>
  )
}
