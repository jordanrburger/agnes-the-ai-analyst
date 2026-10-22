import { ButtonInline, Switch } from '@keboola/design'
import { ArrowDown, ArrowUp, GripVertical } from '@keboola/design/icons'
import { useEffect, useId, useRef, useState, type DragEvent, type ReactNode } from 'react'
import { AppLink } from './AppLink'
import { ArtifactCover, type ArtifactCoverKind } from './ArtifactCover'
import { GlassIcon } from './GlassIcon'
import { IconButton } from './IconButton'
import { ListRow } from './ListRow'
import { SidePanel, SidePanelSection } from './SidePanel'
import { StateView } from './StateView'
import { FINISHED_WORD, STATUS_WORDS } from './statusWords'
import { Iridescence } from './motion'
import './patterns.css'
import './LandingPage.css'

export interface LandingPageProps {
  title: string
  lead?: ReactNode
  aside?: ReactNode
  hero?: ReactNode
  notice?: ReactNode
  children: ReactNode
}

export function LandingPage({ title, lead, aside, hero, notice, children }: LandingPageProps) {
  return (
    <div className="landing-page">
      <div className="landing-page__surface" aria-hidden="true">
        <Iridescence fade="none" follow={1.4} strength={1} detail={5} warp={1.4} sheen={0.22} />
      </div>
      <section className="landing-hero" aria-labelledby="landing-title">
        <div className="landing-hero__text">
          <div className="landing-hero__head">
            <h1 id="landing-title" className="landing-hero__title">
              {title}
            </h1>
            {aside && <div className="landing-hero__aside">{aside}</div>}
          </div>
          {lead && <div className="landing-hero__lead">{lead}</div>}
          {hero && <div className="landing-hero__action">{hero}</div>}
        </div>
      </section>
      {notice && <div className="landing-page__notice">{notice}</div>}
      <div className="landing-page__blocks">{children}</div>
    </div>
  )
}

export function LandingSection({
  id: anchor,
  title,
  aside,
  children,
}: {
  id?: string
  title: string
  aside?: ReactNode
  children: ReactNode
}) {
  const id = `landing-${title.toLowerCase().replace(/[^a-z0-9]+/g, '-')}`
  return (
    <section id={anchor} className="landing-section" aria-labelledby={id}>
      <div className="landing-section__head">
        <h2 id={id} className="landing-section__title">
          {title}
        </h2>
        {aside && <div className="landing-section__aside">{aside}</div>}
      </div>
      {children}
    </section>
  )
}

export interface LandingCardProps {
  id?: string
  title: string
  icon?: ReactNode
  tint?: 'blue' | 'violet' | 'teal'
  count?: number
  link?: { label: string; href: string }
  children: ReactNode
}

const TINT_COLOUR = {
  blue: 'var(--brand-blue)',
  violet: 'var(--brand-violet)',
  teal: 'var(--ds-accent-success-ink)',
} as const

const TINT_SOFT = {
  blue: 'color-mix(in srgb, var(--brand-blue) 10%, var(--ds-surface))',
  violet: 'color-mix(in srgb, var(--brand-violet) 12%, var(--ds-surface))',
  teal: 'var(--ds-accent-success-bg)',
} as const

export function LandingCard({
  id,
  title,
  icon,
  tint = 'blue',
  count,
  link,
  children,
}: LandingCardProps) {
  const body = useRef<HTMLDivElement | null>(null)
  useEffect(() => {
    const el = body.current
    if (!el) return
    const mark = () => {
      const more = el.scrollHeight - el.clientHeight - el.scrollTop > 2
      if (more) el.setAttribute('data-more', '')
      else el.removeAttribute('data-more')
    }
    mark()
    el.addEventListener('scroll', mark, { passive: true })
    const resize = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(mark)
    resize?.observe(el)
    const changes = typeof MutationObserver === 'undefined' ? null : new MutationObserver(mark)
    changes?.observe(el, { childList: true, subtree: true })
    return () => {
      el.removeEventListener('scroll', mark)
      resize?.disconnect()
      changes?.disconnect()
    }
  }, [])
  return (
    <article id={id} className="landing-card" data-tint={tint} data-plain={icon ? undefined : ''}>
      <header className="landing-card__head">
        {icon && (
          <GlassIcon
            size={36}
            radius={12}
            colour={TINT_COLOUR[tint]}
            soft={TINT_SOFT[tint]}
            ink={TINT_COLOUR[tint]}
          >
            {icon}
          </GlassIcon>
        )}
        <h3 className="landing-card__title">{title}</h3>
        {count ? <span className="landing-card__count">{count}</span> : null}
        {link && (
          <AppLink href={link.href} className="landing-card__link">
            {link.label}
          </AppLink>
        )}
      </header>
      <div ref={body} className="landing-card__body">
        {children}
      </div>
    </article>
  )
}

export function LandingCardGrid({ children }: { children: ReactNode }) {
  return <div className="landing-card-grid">{children}</div>
}

export function LandingBoard({
  main,
  side,
  wide,
  even,
}: {
  main: ReactNode
  side: ReactNode
  wide?: ReactNode
  even?: boolean
}) {
  return (
    <div
      className="landing-board"
      data-wide={wide ? '' : undefined}
      data-even={even ? '' : undefined}
    >
      {wide && <div className="landing-board__wide">{wide}</div>}
      <div className="landing-board__main">{main}</div>
      <div className="landing-board__side">{side}</div>
    </div>
  )
}

export function LandingGroup({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="landing-day__group" aria-label={title}>
      <h3 className="landing-day__heading">{title}</h3>
      {children}
    </section>
  )
}

export type LandingRunState = 'done' | 'failed' | 'running' | 'next' | 'needs-you'

const RUN_WORD: Record<LandingRunState, string> = {
  done: FINISHED_WORD,
  failed: STATUS_WORDS.failed,
  running: STATUS_WORDS.running,
  next: STATUS_WORDS.scheduled,
  'needs-you': STATUS_WORDS['needs-you'],
}

export function LandingRunRow({
  time,
  title,
  sub,
  state,
  href,
}: {
  time: string
  title: string
  sub?: string
  state: LandingRunState
  href: string
}) {
  return (
    <ListRow
      size="large"
      href={href}
      mark={<span className="landing-run__time">{time}</span>}
      title={title}
      sub={sub}
      clamp={1}
      trailing={
        <span className="landing-run__state" data-state={state}>
          {RUN_WORD[state]}
        </span>
      }
    />
  )
}

export interface LandingArtifact {
  key: string
  title: string
  href: string
  seed: string
  kind?: ArtifactCoverKind
  cover?: string | null
  meta?: string
}

export function LandingArtifacts({ label, items }: { label: string; items: LandingArtifact[] }) {
  if (items.length === 0) return null
  return (
    <ul className="landing-artifacts" aria-label={label}>
      {items.map((item) => (
        <li key={item.key} className="landing-artifacts__item">
          <AppLink href={item.href} className="landing-artifact">
            <span className="landing-artifact__media" aria-hidden="true">
              {item.cover ? (
                <img src={item.cover} alt="" loading="lazy" decoding="async" />
              ) : (
                <ArtifactCover title={item.title} kind={item.kind ?? 'page'} seed={item.seed} />
              )}
            </span>
            <span className="landing-artifact__body">
              <span className="landing-artifact__title">{item.title}</span>
              {item.meta && <span className="landing-artifact__meta">{item.meta}</span>}
            </span>
          </AppLink>
        </li>
      ))}
    </ul>
  )
}

export function LandingList({
  label,
  shown,
  children,
}: {
  label: string
  shown?: number
  children: ReactNode[]
}) {
  const id = useId()
  const [all, setAll] = useState(false)
  const hidden = shown === undefined ? 0 : Math.max(children.length - shown, 0)
  return (
    <>
      <div id={id} className="landing-list" role="list" aria-label={label}>
        {(all || shown === undefined ? children : children.slice(0, shown)).map((child, index) => (
          <div key={index} role="listitem">
            {child}
          </div>
        ))}
      </div>
      {hidden > 0 && (
        <ButtonInline
          className="landing-list__more"
          color="link"
          aria-expanded={all}
          aria-controls={id}
          onClick={() => setAll(!all)}
        >
          {all ? 'Show fewer' : `Show all ${children.length}`}
        </ButtonInline>
      )}
    </>
  )
}

export function LandingEmpty({
  title,
  children,
  action,
}: {
  title: string
  children: ReactNode
  action?: ReactNode
}) {
  return (
    <section className="landing-empty" aria-label={title}>
      <StateView state="empty" size="page" title={title} message={children} action={action} />
    </section>
  )
}

export interface LandingToggle {
  key: string
  label: string
  description?: string
  checked: boolean
  disabled?: boolean
}

export interface LandingToggleGroup {
  title: string
  description?: string
  orderable?: boolean
  items: LandingToggle[]
}

interface RowOrder {
  index: number
  count: number
  onMove: (key: string, to: number) => void
  dragging: boolean
  over: boolean
  onDragStart: (index: number) => void
  onDragOver: (index: number) => void
  onDrop: (index: number) => void
  onDragEnd: () => void
}

function ToggleRow({
  item,
  onToggle,
  order,
}: {
  item: LandingToggle
  onToggle: (key: string, on: boolean) => void
  order?: RowOrder
}) {
  const id = useId()
  const drag = order
    ? {
        draggable: true,
        onDragStart: (event: DragEvent) => {
          event.dataTransfer.effectAllowed = 'move'
          event.dataTransfer.setData('text/plain', item.key)
          order.onDragStart(order.index)
        },
        onDragOver: (event: DragEvent) => {
          event.preventDefault()
          order.onDragOver(order.index)
        },
        onDrop: (event: DragEvent) => {
          event.preventDefault()
          order.onDrop(order.index)
        },
        onDragEnd: order.onDragEnd,
      }
    : {}
  return (
    <div
      className="landing-toggle"
      data-disabled={item.disabled ? '' : undefined}
      data-orderable={order ? '' : undefined}
      data-dragging={order?.dragging ? '' : undefined}
      data-over={order?.over ? '' : undefined}
      {...drag}
    >
      {order && (
        <span className="landing-toggle__grip" aria-hidden="true">
          <GripVertical size={16} />
        </span>
      )}
      <span className="landing-toggle__text">
        <span id={id} className="landing-toggle__label">
          {item.label}
        </span>
        {item.description && <span className="landing-toggle__hint">{item.description}</span>}
      </span>
      {order && (
        <span className="landing-toggle__move">
          <IconButton
            variant="invisible"
            size="icon"
            label={`Move ${item.label} up`}
            disabled={order.index === 0}
            onClick={() => order.onMove(item.key, order.index - 1)}
          >
            <ArrowUp aria-hidden size={15} />
          </IconButton>
          <IconButton
            variant="invisible"
            size="icon"
            label={`Move ${item.label} down`}
            disabled={order.index === order.count - 1}
            onClick={() => order.onMove(item.key, order.index + 1)}
          >
            <ArrowDown aria-hidden size={15} />
          </IconButton>
        </span>
      )}
      <Switch
        size="small"
        aria-labelledby={id}
        checked={item.checked}
        disabled={item.disabled}
        onCheckedChange={(on) => onToggle(item.key, on)}
      />
    </div>
  )
}

function ToggleList({
  group,
  onToggle,
  onMove,
}: {
  group: LandingToggleGroup
  onToggle: (key: string, on: boolean) => void
  onMove?: (key: string, to: number) => void
}) {
  const [from, setFrom] = useState<number | null>(null)
  const [over, setOver] = useState<number | null>(null)
  const reset = () => {
    setFrom(null)
    setOver(null)
  }
  const orderable = group.orderable && onMove
  return (
    <div className="landing-toggles">
      {group.items.map((item, index) => (
        <ToggleRow
          key={item.key}
          item={item}
          onToggle={onToggle}
          order={
            orderable
              ? {
                  index,
                  count: group.items.length,
                  onMove,
                  dragging: from === index,
                  over: over === index && from !== null && from !== index,
                  onDragStart: setFrom,
                  onDragOver: setOver,
                  onDrop: (to) => {
                    const dragged = from === null ? undefined : group.items[from]
                    if (dragged && from !== to) onMove(dragged.key, to)
                    reset()
                  },
                  onDragEnd: reset,
                }
              : undefined
          }
        />
      ))}
    </div>
  )
}

export function LandingCustomize({
  open,
  onOpenChange,
  title,
  groups,
  onToggle,
  onMove,
  footer,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  title: string
  groups: LandingToggleGroup[]
  onToggle: (key: string, on: boolean) => void
  onMove?: (key: string, to: number) => void
  footer?: ReactNode
}) {
  return (
    <SidePanel open={open} onOpenChange={onOpenChange} title={title} footer={footer}>
      <div className="landing-customize">
        {groups.map((group) => (
          <SidePanelSection key={group.title} title={group.title} description={group.description}>
            <ToggleList group={group} onToggle={onToggle} onMove={onMove} />
          </SidePanelSection>
        ))}
      </div>
    </SidePanel>
  )
}
