import type { ReactNode } from 'react'

export interface IndexCardLinkProps {
  href: string
  title: ReactNode
  description?: ReactNode
  detail?: ReactNode
}

export function IndexCardLink({ href, title, description, detail }: IndexCardLinkProps) {
  return (
    <a
      className="tw:flex tw:h-full tw:flex-col tw:gap-1 tw:text-foreground tw:no-underline"
      href={href}
    >
      <span className="tw:font-semibold" data-card-title="">
        {title}
      </span>
      {description && (
        <>
          {' '}
          <span className="tw:text-sm tw:leading-relaxed tw:text-muted-foreground">
            {description}
          </span>
        </>
      )}
      {detail && (
        <>
          {' '}
          <span className="tw:mt-1 tw:text-xs tw:leading-relaxed tw:text-muted-foreground">
            {detail}
          </span>
        </>
      )}
    </a>
  )
}
