import type { ReactNode } from 'react'
import { AppLink } from './AppLink'

export interface TitleCellProps {
  href: string
  title: ReactNode
  badge?: ReactNode
  description?: string | null
}

export function TitleCell({ href, title, badge, description }: TitleCellProps) {
  const text = description?.trim() ?? ''
  return (
    <span className="title-cell">
      <span className="title-cell__head">
        {badge}
        <AppLink href={href} className="title-cell__link">
          {title}
        </AppLink>
      </span>
      {text && (
        <span className="title-cell__desc" title={text}>
          {text}
        </span>
      )}
    </span>
  )
}
