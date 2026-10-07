import type { ReactNode } from 'react'

export interface NoteProps {
  tone: 'warn' | 'neutral'
  id?: string
  children: ReactNode
  // `primary` for the fix a warning asks for, `secondary` for a way back — the two button
  // weights the Jinja strips use.
  action?: { label: string; href: string; variant: 'primary' | 'secondary' }
}

export function Note({ tone, id, children, action }: NoteProps) {
  return (
    <div className={`note note--${tone}`} id={id}>
      <div className="note__body">{children}</div>
      {action && (
        <span className="note__end">
          <a className={`btn btn-${action.variant} btn-sm`} href={action.href}>
            {action.label}
          </a>
        </span>
      )}
    </div>
  )
}
