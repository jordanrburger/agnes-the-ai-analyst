import { useId, type ReactNode } from 'react'

export interface IndexCardLinkProps {
  href: string
  title: ReactNode
  description?: ReactNode
  detail?: ReactNode
  media?: ReactNode
  /** The media band's height in px; 144 unless a denser grid asks for less. */
  mediaHeight?: number
  /** The media band runs to the card's edges, square-cornered, for a card whose cover is its top. */
  mediaFlush?: boolean
  actions?: ReactNode
  onActivate?: () => void
}

export function IndexCardLink({
  href,
  title,
  description,
  detail,
  media,
  mediaHeight = 144,
  mediaFlush = false,
  actions,
  onActivate,
}: IndexCardLinkProps) {
  const id = useId()
  const describedBy = [description && `${id}-description`, detail && `${id}-detail`]
    .filter(Boolean)
    .join(' ')
  const link = (
    <a
      className="tw:flex tw:h-full tw:flex-col tw:gap-1 tw:text-foreground tw:no-underline tw:wrap-anywhere"
      href={href}
      aria-labelledby={`${id}-title`}
      aria-describedby={describedBy || undefined}
      onClick={(event) => {
        if (!onActivate || event.defaultPrevented) return
        if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0)
          return
        event.preventDefault()
        onActivate()
      }}
    >
      {media && (
        <span
          className="tw:mb-2"
          style={{
            display: 'grid',
            placeItems: 'center',
            height: mediaHeight,
            borderRadius: mediaFlush ? 0 : 'var(--ds-radius-lg)',
            background: 'var(--ds-surface-sunken)',
            overflow: 'hidden',
          }}
          aria-hidden
        >
          {media}
        </span>
      )}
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
  if (!actions) return link
  return (
    <div className="tw:relative tw:h-full">
      {link}
      <div className="tw:absolute tw:right-2 tw:top-2">{actions}</div>
    </div>
  )
}
