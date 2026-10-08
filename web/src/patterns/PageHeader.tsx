import type { ReactNode } from 'react'
import { usePaneHost } from './PaneHost'

export interface PageHeaderProps {
  eyebrow?: string
  title: string
  subtitle?: ReactNode // JSX, never an HTML string
  back?: { href: string; label: string }
  actions?: ReactNode // the page's primary action(s), right-aligned
}

/** The shared page-header markup every Jinja page already renders — see
    app/web/static/style-custom.css `.page-header` family. `back`, when given,
    is a plain link placed above the title, not a new class; its arrow is
    decoration (`aria-hidden`), so the link's name is the label alone. */
export function PageHeader({ eyebrow, title, subtitle, back, actions }: PageHeaderProps) {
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
        {eyebrow && <div className="page-header__eyebrow">{eyebrow}</div>}
        <h1 className="page-header__title">{title}</h1>
        {subtitle && <p className="page-header__subtitle">{subtitle}</p>}
      </div>
      {actions && <div className="page-header__actions">{actions}</div>}
    </section>
  )
}
