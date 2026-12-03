import { Button, ButtonInline } from '@keboola/design'
import { ChevronDown, ChevronRight, XIcon } from '@keboola/design/icons'
import { type ReactNode, useEffect, useRef, useState } from 'react'
import { AgentAvatar, type AgentAvatarState } from './AgentAvatar'
import { AppLink } from './AppLink'
import './ChatCards.css'

export function ChatFold({
  summary,
  children,
  focusOnMount = false,
}: {
  summary: ReactNode
  children: ReactNode
  focusOnMount?: boolean
}) {
  const [open, setOpen] = useState(false)
  const toggle = useRef<HTMLButtonElement>(null)
  const focusFirst = useRef(focusOnMount)
  useEffect(() => {
    if (!focusFirst.current) return
    focusFirst.current = false
    toggle.current?.focus()
  }, [])
  const Chevron = open ? ChevronDown : ChevronRight
  return (
    <div className="tw:flex tw:flex-col tw:gap-2" data-chat-fold>
      <div className="tw:flex tw:justify-center">
        <ButtonInline
          ref={toggle}
          color="muted"
          variant="link-reverse"
          className="chat-fold__toggle"
          aria-expanded={open}
          onClick={() => setOpen(!open)}
        >
          <span className="chat-fold__summary">
            {summary}
            <Chevron aria-hidden className="tw:size-4" />
          </span>
        </ButtonInline>
      </div>
      {open && children}
    </div>
  )
}

export function ChatCard({
  label,
  settled = false,
  children,
}: {
  label: string
  settled?: boolean
  children: ReactNode
}) {
  return (
    <section className="chat-card" aria-label={label} data-settled={settled || undefined}>
      {children}
    </section>
  )
}

export function ChatCardHead({
  mark,
  title,
  sub,
  status,
  onDismiss,
  dismissLabel = 'Dismiss',
}: {
  mark?: ReactNode
  title: ReactNode
  sub?: ReactNode
  status?: ReactNode
  onDismiss?: () => void
  dismissLabel?: string
}) {
  return (
    <div className="chat-card__head">
      {mark}
      <span className="chat-card__who">
        <span className="chat-card__title">{title}</span>
        {sub != null && <span className="chat-card__sub">{sub}</span>}
      </span>
      {status}
      {onDismiss && (
        <Button
          variant="invisible"
          size="small"
          className="chat-card__dismiss"
          aria-label={dismissLabel}
          title={dismissLabel}
          onClick={onDismiss}
        >
          <XIcon aria-hidden size={16} />
        </Button>
      )}
    </div>
  )
}

export function ChatCardStage({ children }: { children: ReactNode }) {
  return <div className="chat-card__stage">{children}</div>
}

export function ChatCardActions({ note, children }: { note?: ReactNode; children: ReactNode }) {
  return (
    <div className="chat-card__actions">
      {note != null ? <span className="chat-card__note">{note}</span> : <span />}
      <span className="chat-card__buttons">{children}</span>
    </div>
  )
}

const sameText = (label: string, text: string | undefined): text is string =>
  text !== undefined && text.startsWith(label.replace(/(…|\.\.\.)$/, '').trimEnd())

export function ChatOption({
  label,
  text,
  disabled,
  onClick,
}: {
  label: string
  text?: string
  disabled?: boolean
  onClick: () => void
}) {
  return (
    <button type="button" className="chat-option" disabled={disabled} onClick={onClick}>
      <span className="chat-option__text">
        <span className="chat-option__label">{sameText(label, text) ? text : label}</span>
        {text && !sameText(label, text) && <span className="chat-option__detail">{text}</span>}
      </span>
      <span className="chat-option__go" aria-hidden />
    </button>
  )
}

export interface WeekStripRow {
  label: string
  days: ReadonlySet<number>
  time: string
  was?: boolean
}

const WEEK = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']

export function WeekStrip({ rows }: { rows: readonly WeekStripRow[] }) {
  return (
    <div className="week-strip">
      {rows.map((row) => (
        <div key={row.label} className="week-strip__row" data-was={row.was || undefined}>
          <span className="week-strip__label">{row.label}</span>
          <span
            className="week-strip__days"
            role="img"
            aria-label={`${row.label}: ${WEEK.filter((_d, i) => row.days.has(i)).join(', ')} at ${row.time}`}
          >
            {WEEK.map((day, index) => (
              <span
                key={day}
                className="week-strip__day"
                data-on={row.days.has(index) || undefined}
              >
                <span className="week-strip__cell" />
                <span className="week-strip__name">{day}</span>
              </span>
            ))}
          </span>
          <span className="week-strip__time">{row.time}</span>
        </div>
      ))}
    </div>
  )
}

export function ChangeRow({
  icon,
  label,
  before,
  after,
  share,
}: {
  icon: ReactNode
  label: string
  before: ReactNode
  after: ReactNode
  share?: { before: number; after: number }
}) {
  return (
    <div className="change-row" data-bar={share ? true : undefined}>
      <span className="change-row__icon" aria-hidden>
        {icon}
      </span>
      <span className="change-row__label">{label}</span>
      {share && (
        <span className="change-row__bar" aria-hidden>
          <span
            style={{ width: `${Math.min(share.before, share.after) * 100}%` }}
            className="change-row__was"
          />
          <span
            style={{ width: `${Math.abs(share.after - share.before) * 100}%` }}
            className={share.after >= share.before ? 'change-row__grow' : 'change-row__cut'}
          />
        </span>
      )}
      <span className="change-row__values">
        <span className="change-row__old">{before}</span>
        <span className="change-row__arrow" aria-hidden />
        <span className="tw:sr-only">becomes</span>
        <span className="change-row__new">{after}</span>
      </span>
    </div>
  )
}

export function PairStage({
  left,
  right,
  link,
  children,
}: {
  left: ReactNode
  right: ReactNode
  link?: ReactNode
  children?: ReactNode
}) {
  return (
    <div className="pair-stage">
      {left}
      <span className="pair-stage__line" aria-hidden>
        {link != null && <span className="pair-stage__link">{link}</span>}
      </span>
      {right}
      {children != null && <div className="pair-stage__below">{children}</div>}
    </div>
  )
}

export function PairNode({
  mark,
  title,
  sub,
  end,
}: {
  mark: ReactNode
  title: string
  sub?: ReactNode
  end?: boolean
}) {
  return (
    <span className="pair-node" data-end={end || undefined}>
      {mark}
      <span className="pair-node__text">
        <span className="pair-node__title">{title}</span>
        {sub != null && <span className="pair-node__sub">{sub}</span>}
      </span>
    </span>
  )
}

export function MarginNote({
  mark,
  label,
  children,
  actions,
  reveal = false,
  settled = false,
}: {
  mark: ReactNode
  label: ReactNode
  children: ReactNode
  actions?: ReactNode
  reveal?: boolean
  settled?: boolean
}) {
  return (
    <div
      className="margin-note"
      data-reveal={reveal || undefined}
      data-settled={settled || undefined}
    >
      <span className="margin-note__mark">{mark}</span>
      <div className="margin-note__body">
        <span className="margin-note__label">{label}</span>
        <div className="margin-note__text">{children}</div>
      </div>
      {actions != null && <div className="margin-note__actions">{actions}</div>}
    </div>
  )
}

export function MarkBadge({ mark, badge }: { mark: ReactNode; badge: ReactNode }) {
  return (
    <span className="mark-badge">
      {mark}
      <span className="mark-badge__badge" aria-hidden>
        {badge}
      </span>
    </span>
  )
}

const tokens = (text: string) => text.match(/\s+|[^\s]+/g) ?? []

export function ChangedWords({ before, after }: { before: string; after: string }) {
  const a = tokens(before)
  const b = tokens(after)
  let start = 0
  while (start < a.length && start < b.length && a[start] === b[start]) start += 1
  let end = 0
  while (
    end < a.length - start &&
    end < b.length - start &&
    a[a.length - 1 - end] === b[b.length - 1 - end]
  )
    end += 1
  const head = b.slice(0, start).join('')
  const goneRaw = a.slice(start, a.length - end).join('')
  const addedRaw = b.slice(start, b.length - end).join('')
  const tail = b.slice(b.length - end).join('')
  const around = addedRaw || goneRaw
  const lead = /^\s*/.exec(around)?.[0] ?? ''
  const trail = /\s*$/.exec(around)?.[0] ?? ''
  const gone = goneRaw.trim()
  const added = addedRaw.trim()
  return (
    <>
      {head}
      {lead}
      {gone && <del className="changed-words__gone">{gone}</del>}
      {gone && added && ' '}
      {added && <mark className="changed-words">{added}</mark>}
      {trail}
      {tail}
    </>
  )
}

export type AgentStepState = 'done' | 'current' | 'waiting' | 'next' | 'idle' | 'failed' | 'stopped'

export interface AgentStep {
  id: string
  name: string
  state: AgentStepState
  caption?: string
  href?: string
}

const STEP_AVATAR: Partial<Record<AgentStepState, AgentAvatarState>> = {
  current: 'working',
  waiting: 'attention',
  failed: 'error',
}

const STEP_WORDS: Record<AgentStepState, string> = {
  done: 'done',
  current: 'working',
  waiting: 'waiting for you',
  next: 'up next',
  idle: '',
  failed: 'failed',
  stopped: 'stopped',
}

export function AgentSteps({ steps }: { steps: readonly AgentStep[] }) {
  return (
    <ol className="agent-steps">
      {steps.map((step, index) => (
        <li key={`${step.id}-${index}`} className="agent-steps__step" data-state={step.state}>
          {index > 0 && (
            <span
              className="agent-steps__line"
              data-done={step.state === 'done' || step.state === 'current' || undefined}
              aria-hidden
            />
          )}
          <span className="agent-steps__avatar">
            <AgentAvatar seed={step.id} size={32} state={STEP_AVATAR[step.state]} />
            {step.state === 'done' && <span className="agent-steps__check" aria-hidden />}
          </span>
          {step.href ? (
            <AppLink className="agent-steps__name" href={step.href}>
              {step.name}
            </AppLink>
          ) : (
            <span className="agent-steps__name">{step.name}</span>
          )}
          {STEP_WORDS[step.state] && <span className="tw:sr-only">{STEP_WORDS[step.state]}</span>}
          {step.caption && <span className="agent-steps__caption">{step.caption}</span>}
        </li>
      ))}
    </ol>
  )
}
