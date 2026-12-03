import { Button, HoverCard, Kbd, ThinkingIndicator } from '@keboola/design'
import {
  ArrowRight,
  ChevronDown,
  Clock,
  Info,
  MessageCircle,
  Pencil,
  Square,
  TriangleAlert,
} from '@keboola/design/icons'
import { usePaneTitleTag } from './PaneHost'
import {
  useEffect,
  useId,
  useRef,
  useState,
  type CSSProperties,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
} from 'react'
import { AgentAvatar } from './AgentAvatar'
import { AppLink } from './AppLink'
import { ListRow } from './ListRow'
import { useLookNext } from './look'
import { dateTime, dayAndClock, daysFrom, toDate } from './moment'
import { ThinkingOrb, type ThinkingMoment } from './motion'
import { OverflowMenu, type OverflowMenuItem } from './OverflowMenu'
import { Timestamp } from './Timestamp'
import './ChatThread.css'

export const chatColumn: CSSProperties = { maxWidth: 752 }

export const chatReading: CSSProperties = { maxWidth: 720 }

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

export function ChatTimeMark({ value, now = new Date() }: { value: string; now?: Date }) {
  const at = toDate(value)
  if (!at) return null
  return (
    <div className="chat-time-mark">
      <Timestamp
        value={value}
        label={daysFrom(at, now) > -7 ? dayAndClock(at, now) : dateTime(at, now)}
        focusable={false}
      />
    </div>
  )
}

export function ChatAnswerActions({ children }: { children: ReactNode }) {
  return <div className="chat-answer-actions">{children}</div>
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
    <div className="chat-thinking" data-moment={moment}>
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

export interface ChatSourceItem {
  id: string
  icon?: ReactNode
  label: string
  kind: string
  title?: string
  href?: string
  external?: boolean
  onOpen?: () => void
}

export interface ChatSourceGroup {
  id: string
  label: string
  note?: string
  items: readonly ChatSourceItem[]
  content?: ReactNode
}

function ChatSourceRow({ item }: { item: ChatSourceItem }) {
  const title = (
    <>
      {item.label} <span className="chat-source__kind">{item.kind}</span>
    </>
  )
  if (item.href !== undefined)
    return (
      <ListRow
        href={item.href}
        newTab={item.external}
        mark={item.icon}
        title={title}
        tooltip={item.title}
        onClick={(event) => {
          if (!item.onOpen || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey)
            return
          event.preventDefault()
          item.onOpen()
        }}
      />
    )
  if (item.onOpen)
    return <ListRow mark={item.icon} title={title} tooltip={item.title} onClick={item.onOpen} />
  return <ListRow interactive={false} mark={item.icon} title={title} tooltip={item.title} />
}

export function ChatSourceList({ groups }: { groups: readonly ChatSourceGroup[] }) {
  return (
    <div className="chat-sources">
      {groups
        .filter((group) => group.items.length > 0 || group.content)
        .map((group) => (
          <section key={group.id} className="chat-sources__group" aria-label={group.label}>
            <p className="chat-sources__heading">{group.label}</p>
            {group.note && <p className="chat-sources__note">{group.note}</p>}
            {group.items.length > 0 && (
              <ul className="chat-sources__list">
                {group.items.map((item) => (
                  <li key={item.id}>
                    <ChatSourceRow item={item} />
                  </li>
                ))}
              </ul>
            )}
            {group.content && <div className="chat-sources__content">{group.content}</div>}
          </section>
        ))}
    </div>
  )
}

export function ChatFootHover({
  icon,
  label,
  note,
  noteTitle,
  after,
  title,
  children,
}: {
  icon?: ReactNode
  label: string
  note?: string
  noteTitle?: string
  after?: string
  title: string
  children: (close: () => void) => ReactNode
}) {
  const [hovered, setHovered] = useState(false)
  const [pinned, setPinned] = useState(false)
  const trigger = useRef<HTMLButtonElement>(null)
  const content = useRef<HTMLDivElement>(null)
  const settled = useRef(false)
  const open = hovered || pinned
  const close = () => {
    settled.current = true
    setPinned(false)
    setHovered(false)
    trigger.current?.focus()
  }
  useEffect(() => {
    if (!pinned) return
    const frame = requestAnimationFrame(() => {
      const rows = content.current?.querySelectorAll<HTMLElement>('a, button') ?? []
      rows.forEach((row) => row.removeAttribute('tabindex'))
      rows[0]?.focus()
    })
    return () => cancelAnimationFrame(frame)
  }, [pinned])
  useEffect(() => {
    if (!pinned) return
    const onPointer = (event: PointerEvent) => {
      const target = event.target as Node
      if (trigger.current?.contains(target) || content.current?.contains(target)) return
      setPinned(false)
      setHovered(false)
    }
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return
      settled.current = true
      setPinned(false)
      setHovered(false)
      trigger.current?.focus()
    }
    document.addEventListener('pointerdown', onPointer)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('pointerdown', onPointer)
      document.removeEventListener('keydown', onKey)
    }
  }, [pinned])
  return (
    <HoverCard
      open={open}
      onOpenChange={(next) => {
        if (next && settled.current) return
        setHovered(next)
      }}
      openDelay={150}
      closeDelay={200}
    >
      <HoverCard.Trigger asChild>
        <button
          ref={trigger}
          type="button"
          className="chat-foot-toggle"
          aria-expanded={open}
          aria-haspopup="dialog"
          onPointerLeave={() => {
            settled.current = false
          }}
          onBlur={() => {
            settled.current = false
          }}
          onClick={() => {
            settled.current = false
            if (open) close()
            else setPinned(true)
          }}
        >
          {icon}
          <span>{label}</span>
          {note && (
            <span className="chat-foot-toggle__note" title={noteTitle}>
              {note}
            </span>
          )}
          {after && <span className="chat-foot-toggle__after">{after}</span>}
        </button>
      </HoverCard.Trigger>
      <HoverCard.Content
        ref={content}
        align="start"
        sideOffset={6}
        collisionPadding={16}
        role="dialog"
        aria-label={title}
        className="tw:p-3"
      >
        <div className="chat-foot-hover">{children(close)}</div>
      </HoverCard.Content>
    </HoverCard>
  )
}

export function ChatSuggestions({
  items,
  disabled,
  onPick,
  onEdit,
}: {
  items: readonly string[]
  disabled?: boolean
  onPick: (text: string) => void
  onEdit?: (text: string) => void
}) {
  const next = useLookNext()
  return (
    <div role="group" aria-label="Ask next" className="chat-suggestions">
      {next && (
        <span className="chat-suggestions__label" aria-hidden>
          Ask next
        </span>
      )}
      {items.slice(0, 3).map((item) => (
        <div key={item} className="chat-suggestion-row">
          <button
            type="button"
            className="chat-suggestion"
            disabled={disabled}
            onClick={() => onPick(item)}
          >
            <ArrowRight aria-hidden />
            <span>{item}</span>
          </button>
          {onEdit && (
            <button
              type="button"
              className="chat-suggestion-edit"
              disabled={disabled}
              aria-label={`Edit before asking: ${item}`}
              title="Edit before asking"
              onClick={() => onEdit(item)}
            >
              <Pencil aria-hidden />
            </button>
          )}
        </div>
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
  href,
}: {
  agent: ChatThreadAgent
  onOpen?: () => void
  openLabel?: string
  href?: string
}) {
  const face = (
    <AgentAvatar seed={agent.seed} size={18} kind={agent.isDefault ? 'default' : 'named'} />
  )
  if (href)
    return (
      <AppLink href={href} className="chat-agent-chip" aria-label={openLabel} externalMark={false}>
        {face}
        {agent.label}
      </AppLink>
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

const showCutText = (event: ReactPointerEvent<HTMLElement>) => {
  const el = event.currentTarget
  el.title = el.scrollWidth > el.clientWidth ? (el.textContent ?? '') : ''
}

export function ChatThreadHeader({
  leading,
  title,
  onTitleClick,
  openTitleLabel,
  chip,
  badges,
  sub,
  actions,
  menu,
  menuLabel = 'More actions',
  panelToggle,
}: {
  leading?: ReactNode
  title: string
  onTitleClick?: () => void
  openTitleLabel?: string
  chip: ReactNode
  badges?: ReactNode
  sub?: ReactNode
  actions?: ReactNode
  menu?: OverflowMenuItem[]
  menuLabel?: string
  panelToggle?: ReactNode
}) {
  const Title = usePaneTitleTag()
  return (
    <header className="chat-thread-header">
      {leading ? <div className="chat-thread-header__leading">{leading}</div> : null}
      <div className="chat-thread-header__who">
        <Title className="chat-thread-header__title" title={title}>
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
        </Title>
        {chip}
        {badges}
        {sub && (
          <p className="chat-thread-header__sub" onPointerEnter={showCutText}>
            {sub}
          </p>
        )}
      </div>
      {(actions || (menu && menu.length > 0) || panelToggle) && (
        <div className="chat-thread-header__actions">
          {actions}
          {menu && menu.length > 0 && (
            <OverflowMenu label={menuLabel} items={menu} variant="invisible" size="icon-sm" />
          )}
          {panelToggle}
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

const NOTICE_ICON = {
  error: TriangleAlert,
  warn: TriangleAlert,
  info: Info,
  stopped: Square,
  waiting: Clock,
} as const

export type ChatNoticeAction =
  | { label: string; onClick: () => void; disabledReason?: string; keyshortcuts?: string }
  | { label: string; href: string; external?: boolean }

function ChatNoticeButton({
  action,
  variant,
}: {
  action: ChatNoticeAction
  variant: 'secondary' | 'invisible'
}) {
  return 'href' in action ? (
    <Button asChild variant={variant} size="small">
      <AppLink href={action.href} external={action.external}>
        {action.label}
      </AppLink>
    </Button>
  ) : (
    <Button
      variant={variant}
      size="small"
      disabledReason={action.disabledReason}
      aria-keyshortcuts={action.keyshortcuts}
      onClick={action.onClick}
    >
      {action.keyshortcuts && (
        <Kbd aria-hidden className="chat-notice__key">
          {action.keyshortcuts}
        </Kbd>
      )}
      {action.label}
    </Button>
  )
}

export function ChatInlineNotice({
  tone,
  details,
  action,
  secondaryAction,
  actionFirst = false,
  actionsLabel,
  children,
}: {
  tone: keyof typeof NOTICE_ICON
  details?: string
  action?: ChatNoticeAction
  secondaryAction?: ChatNoticeAction
  actionFirst?: boolean
  actionsLabel?: string
  children: ReactNode
}) {
  const [open, setOpen] = useState(false)
  const detailsId = useId()
  const notice = useRef<HTMLDivElement>(null)
  const Icon = NOTICE_ICON[tone]
  const quiet = tone === 'stopped' || tone === 'waiting'
  const variant = quiet ? 'invisible' : 'secondary'
  useEffect(() => {
    const el = notice.current
    if (open && el && typeof el.scrollIntoView === 'function')
      el.scrollIntoView({ block: 'nearest' })
  }, [open])
  return (
    <div
      ref={notice}
      className="chat-notice"
      data-tone={tone}
      role={tone === 'info' || quiet ? 'status' : 'alert'}
    >
      <div className="chat-notice__line">
        <Icon aria-hidden className="chat-notice__icon" />
        <span className="chat-notice__text">{children}</span>
        {(action || secondaryAction || details) && (
          <span className="chat-notice__actions">
            {actionsLabel && <span className="chat-notice__actions-label">{actionsLabel}</span>}
            {actionFirst && action && <ChatNoticeButton action={action} variant={variant} />}
            {secondaryAction && <ChatNoticeButton action={secondaryAction} variant="invisible" />}
            {!actionFirst && action && <ChatNoticeButton action={action} variant={variant} />}
            {details && (
              <Button
                variant="invisible"
                size="small"
                aria-expanded={open}
                aria-controls={detailsId}
                onClick={() => setOpen((value) => !value)}
              >
                Details
              </Button>
            )}
          </span>
        )}
      </div>
      {details && (
        <pre id={detailsId} hidden={!open} className="chat-notice__details">
          {details}
        </pre>
      )}
    </div>
  )
}

export function ChatDock({ label, children }: { label: string; children: ReactNode }) {
  return (
    <section className="chat-dock" aria-label={label} aria-live="polite">
      {children}
    </section>
  )
}

export interface ChatDataColumn {
  key: string
  label: string
  numeric?: boolean
}

export function ChatDataTable({
  columns,
  rows,
  caption,
  footer,
  scroll = false,
}: {
  columns: readonly ChatDataColumn[]
  rows: readonly (readonly string[])[]
  caption?: ReactNode
  footer?: ReactNode
  scroll?: boolean
}) {
  return (
    <figure className="chat-data">
      {caption && <figcaption>{caption}</figcaption>}
      <div className={scroll ? 'chat-data__body chat-data__body--scroll' : 'chat-data__body'}>
        <table className="chat-data__table">
          <thead>
            <tr>
              {columns.map((column) => (
                <th
                  key={column.key}
                  scope="col"
                  className={column.numeric ? 'chat-data__num' : undefined}
                >
                  {column.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row, index) => (
              <tr key={index}>
                {columns.map((column, at) => (
                  <td key={column.key} className={column.numeric ? 'chat-data__num' : undefined}>
                    {row[at]}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {footer && <div className="chat-data__foot">{footer}</div>}
    </figure>
  )
}
