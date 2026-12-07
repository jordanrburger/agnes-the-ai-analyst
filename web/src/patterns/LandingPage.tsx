import { ButtonInline, Skeleton, Switch } from '@keboola/design'
import { useEffect, useId, useRef, useState, type ReactNode } from 'react'
import { AppLink } from './AppLink'
import { ArtifactCover, type ArtifactCoverKind } from './ArtifactCover'
import { GlassIcon } from './GlassIcon'
import { ListRow } from './ListRow'
import { QuickFiltered } from './LongList'
import { useQuickFilter, type QuickFilter } from './quickFilter'
import { StateView } from './StateView'
import { FINISHED_WORD, STATUS_WORDS } from './statusWords'
import { Iridescence } from './motion'
import './patterns.css'
import './LandingPage.css'

export interface LandingPageProps {
  title: string
  eyebrow?: ReactNode
  titleTag?: 'h1' | 'h2'
  narrow?: boolean
  lead?: ReactNode
  aside?: ReactNode
  hero?: ReactNode
  notice?: ReactNode
  variant?: 'column'
  still?: boolean
  children: ReactNode
}

export function LandingPage({
  title,
  eyebrow,
  titleTag: Title = 'h1',
  narrow = false,
  lead,
  aside,
  hero,
  notice,
  variant,
  still = false,
  children,
}: LandingPageProps) {
  return (
    <div
      className={narrow ? 'landing-page landing-page--narrow' : 'landing-page'}
      data-variant={variant}
      data-still={still ? '' : undefined}
    >
      <div className="landing-page__surface" aria-hidden="true">
        <Iridescence fade="none" follow={1.4} strength={1} detail={5} warp={1.4} sheen={0.22} />
      </div>
      <section className="landing-hero" aria-labelledby="landing-title">
        <div className="landing-hero__text">
          {eyebrow && <p className="landing-hero__eyebrow">{eyebrow}</p>}
          <div className="landing-hero__head">
            <Title id="landing-title" className="landing-hero__title">
              {title}
            </Title>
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
  count,
  aside,
  quiet,
  quietPending = false,
  children,
}: {
  id?: string
  title: string
  count?: number
  aside?: ReactNode
  quiet?: ReactNode
  quietPending?: boolean
  children?: ReactNode
}) {
  const id = `landing-${title.toLowerCase().replace(/[^a-z0-9]+/g, '-')}`
  return (
    <section id={anchor} className="landing-section" aria-labelledby={id}>
      <div className="landing-section__head">
        <h2 id={id} className="landing-section__title">
          {title}
          {!!count && (
            <>
              {' '}
              <span className="landing-section__count">{count}</span>
            </>
          )}
        </h2>
        {(quiet != null || quietPending) && (
          <p className="landing-section__quiet" aria-busy={quietPending || undefined}>
            {quietPending ? <Skeleton className="landing-section__quiet-skeleton" /> : quiet}
          </p>
        )}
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
  empty?: ReactNode
  loading?: boolean
  children?: ReactNode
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
  empty,
  loading = false,
  children,
}: LandingCardProps) {
  const body = useRef<HTMLDivElement | null>(null)
  const strip = empty !== undefined && empty !== null && empty !== false && !loading
  useEffect(() => {
    const el = body.current
    if (!el) return
    const mark = () => {
      const more = el.scrollHeight - el.clientHeight - el.scrollTop > 2
      if (more) el.setAttribute('data-more', '')
      else el.removeAttribute('data-more')
      if (el.scrollTop > 2) el.setAttribute('data-scrolled', '')
      else el.removeAttribute('data-scrolled')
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
  }, [strip])
  const linkNode = link && (
    <AppLink
      href={link.href}
      className="landing-card__link"
      {...(/^https?:\/\//.test(link.href) ? { target: '_blank', rel: 'noopener noreferrer' } : {})}
    >
      {link.label}
    </AppLink>
  )
  if (strip)
    return (
      <article id={id} className="landing-card landing-card--strip" data-plain="">
        <header className="landing-card__head">
          <h3 className="landing-card__title">{title}</h3>
          <span className="landing-card__strip-note">{empty}</span>
          {linkNode}
        </header>
      </article>
    )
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
        {linkNode}
      </header>
      <div ref={body} className="landing-card__body">
        {loading ? <LandingSkeletonRows /> : children}
      </div>
    </article>
  )
}

export function LandingSkeletonRows({ rows = 3 }: { rows?: number }) {
  return (
    <div className="landing-day__loading" aria-busy="true" aria-label="Loading">
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className="landing-day__skeleton">
          <Skeleton className="landing-day__skeleton-mark" />
          <Skeleton className="landing-day__skeleton-line" />
        </div>
      ))}
    </div>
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

export function LandingArtifacts({
  label,
  items,
  loading = false,
}: {
  label: string
  items: LandingArtifact[]
  loading?: boolean
}) {
  if (loading)
    return (
      <ul className="landing-artifacts" aria-label={label} aria-busy="true">
        {[0, 1, 2, 3].map((i) => (
          <li key={i} className="landing-artifacts__item">
            <span className="landing-artifact" data-skeleton="">
              <Skeleton className="landing-artifact__media" />
              <span className="landing-artifact__body">
                <Skeleton className="landing-artifact__skeleton-line" />
              </span>
            </span>
          </li>
        ))}
      </ul>
    )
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

export function LandingList<I>({
  label,
  items,
  itemKey,
  search,
  shown,
  actions,
  children,
}: {
  label: string
  items: readonly I[]
  itemKey: (item: I) => string
  search: QuickFilter<I>
  shown?: number
  actions?: 'hover'
  children: (item: I) => ReactNode
}) {
  const id = useId()
  const [all, setAll] = useState(false)
  const filter = useQuickFilter(items, search)
  const found = filter.found
  const capped = shown !== undefined && !filter.searching
  const hidden = capped ? Math.max(found.length - shown, 0) : 0
  return (
    <QuickFiltered filter={filter}>
      <div id={id} className="landing-list" role="list" aria-label={label} data-actions={actions}>
        {(all || !capped ? found : found.slice(0, shown)).map((item) => (
          <div key={itemKey(item)} role="listitem">
            {children(item)}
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
          {all ? 'Show fewer' : `Show all ${found.length}`}
        </ButtonInline>
      )}
    </QuickFiltered>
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

function ToggleRow({
  item,
  onToggle,
}: {
  item: LandingToggle
  onToggle: (key: string, on: boolean) => void
}) {
  const id = useId()
  return (
    <div className="landing-toggle" data-disabled={item.disabled ? '' : undefined}>
      <span className="landing-toggle__text">
        <span id={id} className="landing-toggle__label">
          {item.label}
        </span>
        {item.description && <span className="landing-toggle__hint">{item.description}</span>}
      </span>
      <Switch
        aria-labelledby={id}
        checked={item.checked}
        disabled={item.disabled}
        onCheckedChange={(on) => onToggle(item.key, on)}
      />
    </div>
  )
}

export function LandingToggles({
  label,
  items,
  onToggle,
}: {
  label: string
  items: LandingToggle[]
  onToggle: (key: string, on: boolean) => void
}) {
  return (
    <div className="landing-toggles" role="group" aria-label={label}>
      {items.map((item) => (
        <ToggleRow key={item.key} item={item} onToggle={onToggle} />
      ))}
    </div>
  )
}
