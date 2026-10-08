import { useState, type ReactNode } from 'react'
import { hueFor, monogram } from './LogoOrMonogram'
import { usePaneHost } from './PaneHost'

export interface PageHeaderMedia {
  name: string
  src?: string | null
  seed?: string
  shape?: 'cover' | 'avatar'
}

export interface PageHeaderProps {
  eyebrow?: string
  title: string
  subtitle?: ReactNode // JSX, never an HTML string
  back?: { href: string; label: string }
  actions?: ReactNode // the page's primary action(s), right-aligned
  media?: PageHeaderMedia
  badges?: ReactNode
}

function HeaderMedia({ name, src, seed, shape = 'cover' }: PageHeaderMedia) {
  const [failed, setFailed] = useState(false)
  if (src && !failed) {
    return (
      <span className="page-header__media" data-media="image" data-shape={shape} aria-hidden>
        <img src={src} alt="" onError={() => setFailed(true)} />
      </span>
    )
  }
  const hue = hueFor(seed || name)
  return (
    <span
      className="page-header__media"
      data-media="monogram"
      data-shape={shape}
      aria-hidden
      style={{ background: `var(--ds-kind-${hue}-soft)`, color: `var(--ds-kind-${hue})` }}
    >
      {monogram(name)}
    </span>
  )
}

/** The shared page-header markup every Jinja page already renders — see
    app/web/static/style-custom.css `.page-header` family. `back`, when given,
    is a plain link placed above the title, not a new class; its arrow is
    decoration (`aria-hidden`), so the link's name is the label alone. */
export function PageHeader({
  eyebrow,
  title,
  subtitle,
  back,
  actions,
  media,
  badges,
}: PageHeaderProps) {
  const host = usePaneHost()
  if (host)
    return actions ? (
      <div
        className="page-header__actions"
        data-pane-actions
        style={{ justifyContent: 'flex-end' }}
      >
        {actions}
      </div>
    ) : null
  const heading = <h1 className="page-header__title">{title}</h1>
  const text = (
    <>
      {eyebrow && <div className="page-header__eyebrow">{eyebrow}</div>}
      {badges ? (
        <div className="page-header__title-row">
          {heading}
          <span className="page-header__badges">{badges}</span>
        </div>
      ) : (
        heading
      )}
      {subtitle && <p className="page-header__subtitle">{subtitle}</p>}
    </>
  )
  return (
    <section
      className={`page-header page-header--plain${actions ? ' page-header--with-actions' : ''}`}
    >
      <div className="page-header__main">
        {back && (
          <a className="page-header__back" href={back.href}>
            <span aria-hidden="true">←</span> {back.label}
          </a>
        )}
        {media ? (
          <div className="page-header__identity">
            <HeaderMedia key={media.src ?? ''} {...media} />
            <div className="page-header__text">{text}</div>
          </div>
        ) : (
          text
        )}
      </div>
      {actions && <div className="page-header__actions">{actions}</div>}
    </section>
  )
}
