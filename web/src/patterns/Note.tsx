import type { ReactNode } from 'react'

export interface NoteProps {
  tone: 'warn' | 'info'
  id?: string
  children: ReactNode
  action?: { label: string; href: string }
}

/** A warning/info strip above a DetailPage's sections, with an optional
    trailing link action. Same information `admin_package_detail.html`'s
    `.apg-strip` gives, redrawn from tokens a chrome-agnostic pattern can
    use: `.apg-strip` lives in admin_page.css, scoped to admin surfaces only
    (see that file's own header comment), while a pattern component has to
    work on any page. The tone colours are the same `--ds-warn-*` /
    `--ds-info-*` tokens `components.css`'s `.callout-rec` / `.callout-hint`
    already use — a proven-safe, universally-defined family (unlike
    `--ds-accent-info-*`, which the `paper` theme, the shipped default,
    never defines). */
export function Note({ tone, id, children, action }: NoteProps) {
  return (
    <div className={`note note--${tone}`} id={id}>
      <div className="note__body">{children}</div>
      {action && (
        <a className="note__action" href={action.href}>
          {action.label}
        </a>
      )}
    </div>
  )
}
