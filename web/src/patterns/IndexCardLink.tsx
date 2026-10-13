import { useId, type ReactNode } from 'react'

export interface IndexCardLinkProps {
  href: string
  title: ReactNode
  description?: ReactNode
  detail?: ReactNode
}

export function IndexCardLink({ href, title, description, detail }: IndexCardLinkProps) {
  const id = useId()
  const describedBy = [description && `${id}-description`, detail && `${id}-detail`]
    .filter(Boolean)
    .join(' ')
  return (
    <a
      className="tw:flex tw:h-full tw:flex-col tw:gap-1 tw:text-foreground tw:no-underline"
      href={href}
      aria-labelledby={`${id}-title`}
      aria-describedby={describedBy || undefined}
    >
      <span className="tw:font-semibold" data-card-title="" id={`${id}-title`}>
        {title}
      </span>
      {description && (
        <>
          {' '}
          <span
            className="tw:text-sm tw:leading-relaxed tw:text-muted-foreground"
            id={`${id}-description`}
          >
            {description}
          </span>
        </>
      )}
      {detail && (
        <>
          {' '}
          <span
            className="tw:mt-1 tw:text-xs tw:leading-relaxed tw:text-muted-foreground"
            data-card-detail=""
            id={`${id}-detail`}
          >
            {detail}
          </span>
        </>
      )}
    </a>
  )
}
