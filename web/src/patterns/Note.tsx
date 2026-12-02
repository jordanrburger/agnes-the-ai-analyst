import { Button, ButtonInline, Tooltip, TooltipProvider } from '@keboola/design'
import {
  ChevronRight,
  InfoIcon,
  OctagonAlertIcon,
  TriangleAlertIcon,
  XIcon,
} from '@keboola/design/icons'
import { useLayoutEffect, useRef, type ReactNode } from 'react'
import { AppLink } from './AppLink'

export type NoteAction =
  | { label: string; href: string; target?: '_top'; external?: boolean; onClick?: never }
  | { label: string; onClick: () => void; href?: never }

export interface NoteItem {
  id: string
  tone: 'warn' | 'danger' | 'neutral'
  title: ReactNode
  detail?: ReactNode
  action?: NoteAction
  secondary?: NoteAction
  more?: readonly NoteAction[]
  onDismiss?: () => void
  dismissLabel?: string
  dismissHint?: string
}

interface NoteBase {
  id?: string
  role?: 'status' | 'alert'
  heading?: string
  dismissLabel?: string
}

export interface NoteDetails {
  summary: string
  body: ReactNode
}

interface NoteBodyProps extends NoteBase {
  tone: 'warn' | 'neutral' | 'danger'
  icon?: 'warn' | 'neutral' | 'danger'
  children: ReactNode
  details?: NoteDetails
  action?: NoteAction
  actions?: NoteAction[]
  onDismiss?: () => void
  items?: never
}

interface NoteListProps extends NoteBase {
  tone?: never
  icon?: never
  details?: never
  items: NoteItem[]
  children?: ReactNode
  action?: never
  actions?: never
  onDismiss?: never
}

export type NoteProps = NoteBodyProps | NoteListProps

const ICON = { warn: TriangleAlertIcon, danger: OctagonAlertIcon, neutral: InfoIcon } as const

function FixButton({ action }: { action: NoteAction }) {
  return action.onClick ? (
    <Button variant="outline" size="small" className="note__fix" onClick={action.onClick}>
      {action.label}
    </Button>
  ) : (
    <Button variant="outline" size="small" className="note__fix" asChild>
      {action.external ? (
        <AppLink href={action.href} external>
          {action.label}
        </AppLink>
      ) : (
        <a href={action.href} target={action.target}>
          {action.label}
        </a>
      )}
    </Button>
  )
}

function TextAction({ action }: { action: NoteAction }) {
  return action.onClick ? (
    <ButtonInline
      variant="link-reverse"
      color="custom"
      className="note__text-action"
      onClick={action.onClick}
    >
      {action.label}
    </ButtonInline>
  ) : (
    <ButtonInline variant="link-reverse" color="custom" className="note__text-action" asChild>
      <a href={action.href}>{action.label}</a>
    </ButtonInline>
  )
}

function DismissButton({
  onClick,
  label,
  hint,
}: {
  onClick: () => void
  label: string
  hint?: string
}) {
  const button = (
    <Button
      variant="invisible"
      size="small"
      className="note__dismiss"
      aria-label={label}
      onClick={onClick}
    >
      <XIcon aria-hidden size={16} />
    </Button>
  )
  if (!hint) return button
  return (
    <TooltipProvider>
      <Tooltip tooltip={hint} triggerAsChild>
        {button}
      </Tooltip>
    </TooltipProvider>
  )
}

const FOCUSABLE = 'a[href], button:not([disabled])'

function focusNextOutside(root: HTMLElement) {
  const next = Array.from(document.querySelectorAll<HTMLElement>(FOCUSABLE)).find(
    (el) =>
      !root.contains(el) && root.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING,
  )
  next?.focus()
}

function listTone(items: NoteItem[]): NoteItem['tone'] {
  if (items.some((item) => item.tone === 'danger')) return 'danger'
  return items.some((item) => item.tone === 'warn') ? 'warn' : 'neutral'
}

const TONE_ORDER: Record<NoteItem['tone'], number> = { danger: 0, warn: 1, neutral: 2 }

export function byUrgency(items: NoteItem[]): NoteItem[] {
  return [...items].sort((a, b) => TONE_ORDER[a.tone] - TONE_ORDER[b.tone])
}

function NoteList({ id, role, heading, dismissLabel, items, children }: NoteListProps) {
  const tone = listTone(items)
  const root = useRef<HTMLDivElement>(null)
  const dismissing = useRef<{ id: string; index: number; last: boolean } | null>(null)

  useLayoutEffect(() => {
    const pending = dismissing.current
    const el = root.current
    if (!pending || !el || items.some((item) => item.id === pending.id)) return
    dismissing.current = null
    const active = document.activeElement
    if (active && active !== document.body && !el.contains(active)) return
    if (pending.last) {
      focusNextOutside(el)
      return
    }
    const rows = el.querySelectorAll<HTMLElement>('.note__item')
    const row = rows[pending.index] ?? rows[pending.index - 1]
    const target = row?.querySelector<HTMLElement>(FOCUSABLE) ?? el
    target.focus()
  }, [items])

  useLayoutEffect(() => {
    const el = root.current
    return () => {
      const pending = dismissing.current
      if (!pending?.last || !el) return
      const active = document.activeElement
      if (active && active !== document.body && !el.contains(active)) return
      focusNextOutside(el)
    }
  }, [])

  return (
    <div className={`note note--${tone} note--list`} id={id} role={role} ref={root} tabIndex={-1}>
      {heading ? <p className="note__heading note__list-heading">{heading}</p> : null}
      <ul className="note__items">
        {items.map((item, index) => {
          const ItemIcon = ICON[item.tone]
          const onDismiss = item.onDismiss
          return (
            <li key={item.id} className={`note__item note__item--${item.tone}`}>
              <ItemIcon className="note__icon" aria-hidden="true" />
              <div className="note__item-text">
                <p className="note__item-title">{item.title}</p>
                {item.detail ? <p className="note__item-detail">{item.detail}</p> : null}
              </div>
              <div className="note__item-end">
                {item.action ? <FixButton action={item.action} /> : null}
                {item.secondary ? <FixButton action={item.secondary} /> : null}
                {item.more?.map((action) => (
                  <FixButton key={action.label} action={action} />
                ))}
                {onDismiss ? (
                  <DismissButton
                    label={item.dismissLabel ?? dismissLabel ?? 'Dismiss'}
                    hint={item.dismissHint}
                    onClick={() => {
                      dismissing.current = { id: item.id, index, last: items.length === 1 }
                      onDismiss()
                    }}
                  />
                ) : null}
              </div>
            </li>
          )
        })}
      </ul>
      {children}
    </div>
  )
}

function Details({ details }: { details: NoteDetails }) {
  return (
    <details className="note__details">
      <summary className="note__details-summary pattern-hit">
        <ChevronRight className="note__details-chevron" aria-hidden size={14} />
        {details.summary}
      </summary>
      <div className="note__details-body">{details.body}</div>
    </details>
  )
}

export function Note(props: NoteProps) {
  if (props.items) return props.items.length > 0 ? <NoteList {...props} /> : null
  const {
    tone,
    icon,
    id,
    role,
    heading,
    children,
    details,
    action,
    actions,
    onDismiss,
    dismissLabel,
  } = props
  const Icon = ICON[icon ?? tone]
  const fixes = actions ?? []
  if (heading || fixes.length > 0 || onDismiss || details) {
    return (
      <div
        className={`note note--${tone} note--stacked${heading ? ' note--headed' : ''}`}
        id={id}
        role={role}
      >
        <Icon className="note__icon" data-icon={icon} aria-hidden="true" />
        <div className="note__body">
          {heading ? <p className="note__heading">{heading}</p> : null}
          <div className="note__content">{children}</div>
          {details ? <Details details={details} /> : null}
          {fixes.length > 0 ? (
            <div className="note__actions">
              <FixButton action={fixes[0]!} />
              {fixes.slice(1).map((a) => (
                <TextAction key={a.label} action={a} />
              ))}
            </div>
          ) : action ? (
            <div className="note__actions">
              <TextAction action={action} />
            </div>
          ) : null}
        </div>
        {onDismiss ? <DismissButton onClick={onDismiss} label={dismissLabel ?? 'Dismiss'} /> : null}
      </div>
    )
  }
  return (
    <div className={`note note--${tone}`} id={id} role={role}>
      {tone === 'warn' || icon ? (
        <Icon className="note__icon" data-icon={icon} aria-hidden="true" />
      ) : null}
      <div className="note__body">{children}</div>
      {action ? (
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
      ) : null}
    </div>
  )
}
