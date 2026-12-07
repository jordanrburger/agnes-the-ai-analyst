import { Skeleton } from '@keboola/design'
import type { ReactNode } from 'react'
import { usePaneHost } from './PaneHost'
import { rememberedShape } from './homeShape'
import './patterns.css'

export type PageSkeletonKind =
  | 'page'
  | 'index'
  | 'detail'
  | 'form'
  | 'prose'
  | 'builder'
  | 'home'
  | 'viewer'

export interface PageSkeletonProps {
  kind?: PageSkeletonKind
  label?: ReactNode
  single?: boolean
  nav?: boolean
  classic?: boolean
}

const ROWS = 6

function Bar({ slot, height = 'xxs' }: { slot: string; height?: 'xxs' | 'md' | 'lg' }) {
  return (
    <div className={`page-skeleton__${slot}`}>
      <Skeleton height={height} />
    </div>
  )
}

function Header() {
  return (
    <div className="page-skeleton__header">
      <Bar slot="title" height="md" />
      <Bar slot="subtitle" />
    </div>
  )
}

function Rows({ count = ROWS }: { count?: number }) {
  return (
    <div className="page-skeleton__rows">
      {Array.from({ length: count }, (_, row) => (
        <div className="page-skeleton__row" key={row}>
          <Bar slot="cell" />
          <Bar slot="cell" />
          <Bar slot="cell" />
        </div>
      ))}
    </div>
  )
}

function Block({ lines = 3 }: { lines?: number }) {
  return (
    <div className="page-skeleton__block">
      <Bar slot="heading" height="md" />
      {Array.from({ length: lines }, (_, line) => (
        <Bar slot="line" key={line} />
      ))}
    </div>
  )
}

function Field() {
  return (
    <div className="page-skeleton__field">
      <Bar slot="label" />
      <Bar slot="input" height="lg" />
    </div>
  )
}

const HOME_ITEMS = 4

function HomeItem() {
  return (
    <div className="page-skeleton__home-item">
      <div className="page-skeleton__home-mark" />
      <div className="page-skeleton__home-lines">
        <Bar slot="meta" />
        <Bar slot="line" />
        <Bar slot="line" />
      </div>
    </div>
  )
}

function Home() {
  return (
    <div className="page-skeleton__home">
      <div className="page-skeleton__home-head">
        <div className="page-skeleton__home-title-row">
          <Bar slot="title" height="lg" />
          <Bar slot="customize" />
        </div>
        <Bar slot="date" />
      </div>
      <div className="page-skeleton__home-ask" />
      <div className="page-skeleton__home-chips">
        {[0, 1, 2].map((chip) => (
          <div className="page-skeleton__home-chip" key={chip} />
        ))}
      </div>
      <div className="page-skeleton__home-section">
        <Bar slot="heading" height="md" />
        <div className="page-skeleton__home-list">
          {Array.from({ length: HOME_ITEMS }, (_, item) => (
            <HomeItem key={item} />
          ))}
        </div>
      </div>
      <div className="page-skeleton__home-section">
        <Bar slot="heading" height="md" />
        <div className="page-skeleton__home-list" data-empty="" />
      </div>
    </div>
  )
}

function HomeCard({ rows, tall = false }: { rows: number; tall?: boolean }) {
  return (
    <div className="page-skeleton__home-card" data-tall={tall ? '' : undefined}>
      <Bar slot="heading" height="md" />
      {Array.from({ length: rows }, (_, row) => (
        <Bar slot="line" key={row} />
      ))}
    </div>
  )
}

function HomeClassic() {
  return (
    <div className="page-skeleton__home page-skeleton__home--classic" {...rememberedShape()}>
      <div className="page-skeleton__home-head">
        <Bar slot="title" height="md" />
      </div>
      <div className="page-skeleton__home-ask" />
      <div className="page-skeleton__home-prompts">
        {[0, 1, 2].map((prompt) => (
          <div className="page-skeleton__home-prompt" key={prompt} />
        ))}
      </div>
      <div className="page-skeleton__home-section">
        <Bar slot="heading" height="md" />
        <div className="page-skeleton__home-tiles">
          {[0, 1, 2, 3].map((tile) => (
            <div className="page-skeleton__home-tile" key={tile} />
          ))}
        </div>
      </div>
      <div className="page-skeleton__home-grid">
        <HomeCard rows={2} />
        <HomeCard rows={4} tall />
        <HomeCard rows={2} />
        <HomeCard rows={3} />
      </div>
      <div className="page-skeleton__home-start">
        <div className="page-skeleton__home-section page-skeleton__home-lead">
          <Bar slot="heading" height="md" />
          <div className="page-skeleton__home-tiles">
            {[0, 1, 2, 3].map((tile) => (
              <div className="page-skeleton__home-tile" key={tile} />
            ))}
          </div>
          <div className="page-skeleton__home-card page-skeleton__home-lead-card">
            <Bar slot="line" />
            <Bar slot="line" />
          </div>
        </div>
        <div className="page-skeleton__home-start-head">
          <Bar slot="heading" height="md" />
          <Bar slot="line" />
        </div>
        <div className="page-skeleton__home-start-tiles">
          {[0, 1, 2, 3].map((tile) => (
            <div className="page-skeleton__home-start-tile" key={tile} />
          ))}
        </div>
      </div>
    </div>
  )
}

function Viewer() {
  return (
    <div className="page-skeleton__viewer">
      <div className="page-skeleton__viewer-bar">
        <SkeletonShape size="icon" />
        <span className="page-skeleton__viewer-name">
          <SkeletonText width={100} />
        </span>
        <span className="page-skeleton__viewer-actions">
          <SkeletonShape size="icon" />
          <SkeletonShape size="icon" />
          <SkeletonShape size="icon" />
        </span>
      </div>
      <div className="page-skeleton__viewer-canvas" />
    </div>
  )
}

function Body({
  kind,
  single,
  classic,
}: {
  kind: PageSkeletonKind
  single: boolean
  classic: boolean
}) {
  if (kind === 'home') return classic ? <HomeClassic /> : <Home />
  if (kind === 'viewer') return <Viewer />
  if (kind === 'detail' && single)
    return (
      <div className="page-skeleton__main">
        <Block lines={4} />
        <Block />
      </div>
    )
  if (kind === 'detail')
    return (
      <div className="page-skeleton__cols">
        <div className="page-skeleton__main">
          <Block lines={4} />
          <Block />
        </div>
        <div className="page-skeleton__aside">
          <Block lines={4} />
        </div>
      </div>
    )
  if (kind === 'builder')
    return (
      <div className="page-skeleton__cols">
        <div className="page-skeleton__main">
          <Block lines={4} />
          <Bar slot="input" height="lg" />
        </div>
        <div className="page-skeleton__aside">
          <Field />
          <Field />
        </div>
      </div>
    )
  if (kind === 'form')
    return (
      <div className="page-skeleton__block">
        <Bar slot="heading" height="md" />
        <Field />
        <Field />
        <Field />
      </div>
    )
  if (kind === 'prose')
    return (
      <div className="page-skeleton__prose">
        {Array.from({ length: 9 }, (_, line) => (
          <Bar slot="line" key={line} />
        ))}
      </div>
    )
  return (
    <>
      {kind === 'index' && (
        <div className="page-skeleton__toolbar">
          <Bar slot="search" height="lg" />
          <Bar slot="action" height="lg" />
        </div>
      )}
      <Rows />
    </>
  )
}

export function PageSkeleton({
  kind = 'page',
  label = 'Loading…',
  single = false,
  nav = false,
  classic = false,
}: PageSkeletonProps) {
  const host = usePaneHost()
  return (
    <div
      className="page-skeleton"
      data-kind={kind}
      data-classic={classic ? '' : undefined}
      data-in-pane={host ? '' : undefined}
      data-page-skeleton
      role="status"
    >
      <span className="tw:sr-only">{label}</span>
      <div aria-hidden="true" className={nav ? 'page-skeleton__with-nav' : undefined}>
        {nav && <div className="page-skeleton__nav" />}
        <div className={nav ? 'page-skeleton__article' : undefined}>
          {!host && kind !== 'home' && kind !== 'viewer' && <Header />}
          <Body kind={kind} single={single} classic={classic} />
        </div>
      </div>
    </div>
  )
}

export function SkeletonRows({ columns, label }: { columns: number; label: ReactNode }) {
  return Array.from({ length: ROWS }, (_, row) => (
    <tr className="index-row-skeleton" key={row} aria-hidden={row > 0 ? 'true' : undefined}>
      {Array.from({ length: columns }, (_, column) => (
        <td key={column}>
          {row === 0 && column === 0 && (
            <span className="tw:sr-only" role="status">
              {label}
            </span>
          )}
          <div className="page-skeleton__cell" aria-hidden="true">
            <Skeleton height="xxs" />
          </div>
        </td>
      ))}
    </tr>
  ))
}

export function SkeletonCards({ label }: { label: ReactNode }) {
  return (
    <div className="index-cards" data-page-skeleton>
      <span className="tw:sr-only" role="status">
        {label}
      </span>
      {Array.from({ length: ROWS }, (_, card) => (
        <article className="index-card index-card--skeleton" key={card} aria-hidden="true">
          <div className="index-card__body">
            <Bar slot="title" height="md" />
            <Bar slot="line" />
            <Bar slot="line" />
          </div>
        </article>
      ))}
    </div>
  )
}

export type SkeletonTextWidth = 20 | 30 | 40 | 50 | 60 | 70 | 80 | 90 | 100

export function SkeletonText({
  width,
  size = 'line',
}: {
  width: SkeletonTextWidth
  size?: 'line' | 'title'
}) {
  return (
    <span className="skeleton-text" data-width={width} aria-hidden="true">
      <Skeleton height={size === 'title' ? 'xs' : 'xxs'} className="skeleton-text__fill" />
    </span>
  )
}

export function SkeletonShape({
  size,
  round = false,
}: {
  size: 'avatar' | 'icon' | 'button' | 'hero' | 'chip'
  round?: boolean
}) {
  return (
    <span
      className="skeleton-shape"
      data-size={size}
      data-round={round ? '' : undefined}
      aria-hidden="true"
    >
      <Skeleton height="2xl" className="skeleton-shape__fill" />
    </span>
  )
}

export function SkeletonBlock({ label, lines = 3 }: { label: ReactNode; lines?: number }) {
  return (
    <div className="state-skeleton" data-state-kind="loading" role="status">
      <span className="tw:sr-only">{label}</span>
      <div className="state-skeleton__lines" aria-hidden="true">
        {Array.from({ length: lines }, (_, line) => (
          <Bar slot="line" key={line} />
        ))}
      </div>
    </div>
  )
}
