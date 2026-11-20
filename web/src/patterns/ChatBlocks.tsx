import type { ReactNode } from 'react'
import './ChatBlocks.css'

export function ChatCaption({
  icon,
  title,
  meta,
  actions,
}: {
  icon?: ReactNode
  title: ReactNode
  meta?: ReactNode
  actions?: ReactNode
}) {
  return (
    <header className="chat-caption">
      {icon && (
        <span className="chat-caption__icon" aria-hidden>
          {icon}
        </span>
      )}
      <span className="chat-caption__text">
        <span className="chat-caption__title">{title}</span>
        {meta && <span className="chat-caption__meta">{meta}</span>}
      </span>
      {actions && <span className="chat-caption__actions">{actions}</span>}
    </header>
  )
}

export function ChatKeyNumber({
  label,
  value,
  unit,
  caption,
}: {
  label: string
  value: ReactNode
  unit?: ReactNode
  caption: ReactNode
}) {
  return (
    <section className="chat-key" aria-label={label}>
      {caption}
      <span className="chat-key__value">
        {value}
        {unit && <span className="chat-key__unit">{unit}</span>}
      </span>
    </section>
  )
}

export function ChatFigure({
  label,
  caption,
  children,
}: {
  label: string
  caption: ReactNode
  children: ReactNode
}) {
  return (
    <figure className="chat-figure" aria-label={label}>
      {caption}
      <div className="chat-figure__body">{children}</div>
    </figure>
  )
}

export type ChatThingTone = 'doc' | 'pdf' | 'slides' | 'sheet' | 'app'

export interface ChatThingItem {
  key: string
  kind: ReactNode
  tone?: ChatThingTone
  name: ReactNode
  hint?: ReactNode
  meta?: ReactNode
  snippet?: ReactNode
  actions?: ReactNode
  hoverActions?: ReactNode
}

export function ChatThingList({
  label,
  caption,
  items,
  footer,
}: {
  label: string
  caption: ReactNode
  items: readonly ChatThingItem[]
  footer?: ReactNode
}) {
  return (
    <section className="chat-things" aria-label={label}>
      {caption}
      <ul className="chat-things__list">
        {items.map((item) => (
          <li key={item.key} className="chat-things__row">
            <span className="chat-things__kind" data-tone={item.tone} aria-hidden>
              {item.kind}
            </span>
            <span className="chat-things__body">
              <span className="chat-things__name">
                {item.name}
                {item.hint && <span className="chat-things__hint">{item.hint}</span>}
              </span>
              {item.meta && <span className="chat-things__meta">{item.meta}</span>}
              {item.snippet && <span className="chat-things__snippet">{item.snippet}</span>}
            </span>
            {(item.actions || item.hoverActions) && (
              <span className="chat-things__actions">
                {item.hoverActions && (
                  <span className="chat-things__hover">{item.hoverActions}</span>
                )}
                {item.actions}
              </span>
            )}
          </li>
        ))}
      </ul>
      {footer && <div className="chat-things__more">{footer}</div>}
    </section>
  )
}
