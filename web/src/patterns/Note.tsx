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

/** A warning or neutral strip above a DetailPage's sections, with an
    optional trailing button-styled link. Same information `admin_package_detail.html`'s
    `.apg-strip` gives, redrawn from tokens a chrome-agnostic pattern can
    use: `.apg-strip` lives in admin_page.css, scoped to admin surfaces only
    (see that file's own header comment), while a pattern component has to
    work on any page. `neutral` is `.apg-strip`'s untinted default; `warn`
    uses the same `--ds-warn-*` tokens `components.css`'s `.callout-rec`
    already uses — a universally-defined family. */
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
