import { ThinkingIndicator } from '@keboola/design'
import {
  ArrowRight,
  ChevronDown,
  Info,
  MessageCircle,
  OctagonAlert,
  TriangleAlert,
} from '@keboola/design/icons'
import { useId, useState, type CSSProperties, type ReactNode } from 'react'
import { AgentAvatar } from './AgentAvatar'
import { useLookNext } from './look'
import { ThinkingOrb, type ThinkingMoment } from './motion'
import { OverflowMenu, type OverflowMenuItem } from './OverflowMenu'
import './ChatThread.css'

export const chatColumn: CSSProperties = { maxWidth: 752 }

export function ChatAnswerFoot({ row, children }: { row: ReactNode; children?: ReactNode }) {
  return (
    <div className="chat-foot">
      <div className="chat-foot__row">{row}</div>
      {children}
    </div>
  )
}

export function ChatAnswerFrame({
  latest = false,
  after,
  children,
}: {
  latest?: boolean
  after?: ReactNode
  children: ReactNode
}) {
  return (
    <div className="chat-answer-frame" data-latest={latest || undefined}>
      {children}
      {after && <div className="chat-answer-frame__after">{after}</div>}
    </div>
  )
}

export function ChatAnswerActions({ time, children }: { time?: ReactNode; children: ReactNode }) {
  return (
    <div className="chat-answer-actions">
      {time && <span className="chat-answer-actions__time">{time}</span>}
      {children}
    </div>
  )
}

export function ChatThinking({
  label,
  moment = 'thinking',
}: {
  label: string
  moment?: ThinkingMoment
}) {
  const next = useLookNext()
  if (!next) return <ThinkingIndicator label={label} />
  return (
    <div className="chat-thinking">
      <ThinkingOrb moment={moment} size={20} label={label} />
      <span className="chat-thinking__label" aria-hidden>
        {label}
      </span>
    </div>
  )
}

export function ChatProcess({ children }: { children: ReactNode }) {
  return <div className="chat-process">{children}</div>
}

export function ChatFootToggles({ children }: { children: ReactNode }) {
  return <span className="chat-foot__toggles">{children}</span>
}

export function ChatFootPanel({
  id,
  open,
  children,
}: {
  id: string
  open: boolean
  children: ReactNode
}) {
  return (
    <div id={id} hidden={!open} className="chat-foot__panel">
      {children}
    </div>
  )
}

export function ChatFootToggle({
  icon,
  label,
  count,
  note,
  noteTitle,
  open,
  controls,
  onToggle,
}: {
  icon?: ReactNode
  label: string
  count?: number
  note?: string
  noteTitle?: string
  open: boolean
  controls: string
  onToggle: () => void
}) {
  return (
    <button
      type="button"
      className="chat-foot-toggle"
      aria-expanded={open}
      aria-controls={controls}
      onClick={onToggle}
    >
      {icon}
      <span>{label}</span>
      {count !== undefined && <span className="chat-foot-toggle__count">{count}</span>}
      {note && (
        <span className="chat-foot-toggle__note" title={noteTitle}>
          {note}
        </span>
      )}
      <ChevronDown aria-hidden className="chat-foot-toggle__chevron" />
    </button>
  )
}

export function ChatSuggestions({
  items,
  disabled,
  onPick,
}: {
  items: readonly string[]
  disabled?: boolean
  onPick: (text: string) => void
}) {
  return (
    <div role="group" aria-label="Ask next" className="chat-suggestions">
      {items.map((item) => (
        <button
          key={item}
          type="button"
          className="chat-suggestion"
          disabled={disabled}
          onClick={() => onPick(item)}
        >
          <ArrowRight aria-hidden />
          <span>{item}</span>
        </button>
      ))}
    </div>
  )
}

export interface ChatThreadAgent {
  label: string
  seed: string
  isDefault: boolean
}

export function ChatAgentChip({
  agent,
  onOpen,
  openLabel,
}: {
  agent: ChatThreadAgent
  onOpen?: () => void
  openLabel?: string
}) {
  const face = (
    <AgentAvatar seed={agent.seed} size={18} kind={agent.isDefault ? 'default' : 'named'} />
  )
  if (onOpen)
    return (
      <button type="button" className="chat-agent-chip" aria-label={openLabel} onClick={onOpen}>
        {face}
        {agent.label}
      </button>
    )
  return (
    <span className="chat-agent-chip">
      {face}
      {agent.label}
    </span>
  )
}

export function ChatThreadHeader({
  title,
  onTitleClick,
  openTitleLabel,
  chip,
  badges,
  sub,
  actions,
  menu,
  menuLabel = 'More actions',
}: {
  title: string
  onTitleClick?: () => void
  openTitleLabel?: string
  chip: ReactNode
  badges?: ReactNode
  sub?: ReactNode
  actions?: ReactNode
  menu?: OverflowMenuItem[]
  menuLabel?: string
}) {
  return (
    <header className="chat-thread-header">
      <div className="chat-thread-header__who">
        <h1 className="chat-thread-header__title" title={title}>
          {onTitleClick ? (
            <button
              type="button"
              className="chat-thread-header__title-button"
              aria-label={openTitleLabel}
              onClick={onTitleClick}
            >
              {title}
            </button>
          ) : (
            title
          )}
        </h1>
        {chip}
        {badges}
        {sub && <p className="chat-thread-header__sub">{sub}</p>}
      </div>
      {(actions || (menu && menu.length > 0)) && (
        <div className="chat-thread-header__actions">
          {actions}
          {menu && menu.length > 0 && <OverflowMenu label={menuLabel} items={menu} />}
        </div>
      )}
    </header>
  )
}

export interface ChatStarterChip {
  id: string
  label: string
  reason?: string
  trailing?: ReactNode
  ariaLabel?: string
}

export function ChatStarterChips({
  items,
  disabled,
  onPick,
}: {
  items: readonly ChatStarterChip[]
  disabled?: boolean
  onPick: (id: string) => void
}) {
  return (
    <div className="chat-starters">
      {items.map((item) => (
        <button
          key={item.id}
          type="button"
          className="chat-starter"
          aria-label={item.ariaLabel}
          disabled={disabled}
          onClick={() => onPick(item.id)}
        >
          <MessageCircle aria-hidden />
          <span className="chat-starter__label">{item.label}</span>
          {item.reason && <span className="chat-starter__reason">{item.reason}</span>}
          {item.trailing}
        </button>
      ))}
    </div>
  )
}

export function ChatCardEyebrow({ icon, children }: { icon?: ReactNode; children: ReactNode }) {
  return (
    <p className="chat-card-eyebrow">
      {icon}
      {children}
    </p>
  )
}

const NOTICE_ICON = { error: OctagonAlert, warn: TriangleAlert, info: Info } as const

export function ChatInlineNotice({
  tone,
  details,
  action,
  children,
}: {
  tone: keyof typeof NOTICE_ICON
  details?: string
  action?: { label: string; onClick: () => void }
  children: ReactNode
}) {
  const [open, setOpen] = useState(false)
  const detailsId = useId()
  const Icon = NOTICE_ICON[tone]
  return (
    <div className="chat-notice" data-tone={tone} role={tone === 'info' ? 'status' : 'alert'}>
      <p className="chat-notice__line">
        <Icon aria-hidden className="chat-notice__icon" />
        <span>{children}</span>
        {action && (
          <button type="button" className="chat-notice__link" onClick={action.onClick}>
            {action.label}
          </button>
        )}
        {details && (
          <button
            type="button"
            className="chat-notice__link chat-notice__link--quiet"
            aria-expanded={open}
            aria-controls={detailsId}
            onClick={() => setOpen((value) => !value)}
          >
            Details
          </button>
        )}
      </p>
      {details && (
        <pre id={detailsId} hidden={!open} className="chat-notice__details">
          {details}
        </pre>
      )}
    </div>
  )
}

export interface ChatFileCardItem {
  id: string
  name: string
  meta?: string
  kind?: string
  actions?: ReactNode
  onOpen: () => void
}

export function ChatFileCards({ items }: { items: readonly ChatFileCardItem[] }) {
  return (
    <ul className="chat-files">
      {items.map((item) => (
        <li key={item.id} className="chat-file">
          <button
            type="button"
            className="chat-file__open"
            onClick={item.onOpen}
            aria-label={`Open ${item.name}`}
          >
            <span className="chat-file__kind" aria-hidden>
              {item.kind ?? 'FILE'}
            </span>
            <span className="chat-file__text">
              <span className="chat-file__name">{item.name}</span>
              {item.meta && <span className="chat-file__meta">{item.meta}</span>}
            </span>
          </button>
          {item.actions && <span className="chat-file__actions">{item.actions}</span>}
        </li>
      ))}
    </ul>
  )
}

export function ChatDock({ label, children }: { label: string; children: ReactNode }) {
  return (
    <section className="chat-dock" aria-label={label} aria-live="polite">
      {children}
    </section>
  )
}
