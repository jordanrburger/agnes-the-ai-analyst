import { Button } from '@keboola/design'
import type { ReactNode } from 'react'

export interface NoteProps {
  tone: 'warn' | 'neutral'
  id?: string
  children: ReactNode
  // `primary` for the fix a warning asks for, `secondary` for a way back — the two button
  // weights the Jinja strips use.
  // `onClick` instead of `href` when the fix is a state change on the same page.
  action?:
    | { label: string; href: string; variant: 'primary' | 'secondary'; onClick?: never }
    | { label: string; onClick: () => void; variant: 'primary' | 'secondary'; href?: never }
}

export function Note({ tone, id, children, action }: NoteProps) {
  return (
    <div className={`note note--${tone}`} id={id}>
      <div className="note__body">{children}</div>
      {action && (
        <span className="note__end">
          {action.onClick ? (
            <Button
              type="button"
              size="small"
              variant={action.variant === 'primary' ? 'primary' : 'outline'}
              onClick={action.onClick}
            >
              {action.label}
            </Button>
          ) : (
            <a className={`btn btn-${action.variant} btn-sm`} href={action.href}>
              {action.label}
            </a>
          )}
        </span>
      )}
    </div>
  )
}
