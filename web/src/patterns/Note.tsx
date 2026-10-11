import { ButtonInline } from '@keboola/design'
import { InfoIcon, TriangleAlertIcon } from '@keboola/design/icons'
import type { ReactNode } from 'react'

export interface NoteProps {
  tone: 'warn' | 'neutral'
  id?: string
  heading?: string
  children: ReactNode
  action?:
    | { label: string; href: string; onClick?: never }
    | { label: string; onClick: () => void; href?: never }
}

export function Note({ tone, id, heading, children, action }: NoteProps) {
  const Icon = tone === 'warn' ? TriangleAlertIcon : InfoIcon
  return (
    <div className={`note note--${tone}${heading ? ' note--headed' : ''}`} id={id}>
      {heading ? (
        <div className="note__body">
          <p className="note__heading">
            <Icon className="note__icon" aria-hidden="true" />
            {heading}
          </p>
          <div className="note__content">{children}</div>
        </div>
      ) : (
        <>
          {tone === 'warn' && <Icon className="note__icon" aria-hidden="true" />}
          <div className="note__body">{children}</div>
        </>
      )}
      {action && (
        <span className="note__end">
          {action.onClick ? (
            <ButtonInline color="link" className="pattern-hit" onClick={action.onClick}>
              {action.label}
            </ButtonInline>
          ) : (
            <ButtonInline asChild color="link" className="pattern-hit">
              <a href={action.href}>{action.label}</a>
            </ButtonInline>
          )}
        </span>
      )}
    </div>
  )
}
