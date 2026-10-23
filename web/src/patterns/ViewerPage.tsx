import { Badge } from '@keboola/design'
import { ArrowLeft, Presentation, X } from '@keboola/design/icons'
import { useEffect, useRef, type ReactNode } from 'react'
import { ApiError } from '../api/errors'
import { AppLink } from './AppLink'
import { IconButton } from './IconButton'
import type { QueryLike } from './IndexPage'
import { OverflowMenu, type OverflowMenuItem } from './OverflowMenu'
import { PageSkeleton } from './PageSkeleton'
import { SidePanel } from './SidePanel'
import './ViewerPage.css'

export interface ViewerPanel {
  value: string
  label: string
  icon: ReactNode
  count?: number
  wideOnly?: boolean
  body: ReactNode
  footer?: ReactNode
}

export interface ViewerBar {
  back: { href: string; label: string }
  lead?: ReactNode
  title: string
  marks?: ReactNode
  secondaryAction?: ReactNode
  present?: boolean
  primaryAction?: ReactNode
  menu?: OverflowMenuItem[]
  menuLabel?: string
}

export interface ViewerPageProps<T> {
  query: QueryLike<T>
  bar: (entity: T) => ViewerBar
  banners?: (entity: T) => ReactNode
  canvas: (entity: T) => ReactNode
  panels?: (entity: T) => ViewerPanel[]
  panel: string | null
  onPanelChange: (panel: string | null) => void
  presenting?: boolean
  onPresentingChange?: (presenting: boolean) => void
  loading: ReactNode
  failed?: ReactNode
  notFound: ReactNode
  children?: ReactNode
}

function isNotFound(error: unknown): boolean {
  return error instanceof ApiError && error.status === 404
}

function Present({ onExit, children }: { onExit: () => void; children: ReactNode }) {
  const root = useRef<HTMLDivElement | null>(null)
  const exit = useRef(onExit)
  exit.current = onExit
  useEffect(() => {
    const node = root.current
    node?.focus()
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') exit.current()
    }
    let entered = false
    const onFullscreen = () => {
      if (document.fullscreenElement) entered = true
      else if (entered) exit.current()
    }
    document.addEventListener('keydown', onKey)
    document.addEventListener('fullscreenchange', onFullscreen)
    void node?.requestFullscreen?.().catch(() => undefined)
    return () => {
      document.removeEventListener('keydown', onKey)
      document.removeEventListener('fullscreenchange', onFullscreen)
      if (document.fullscreenElement) void document.exitFullscreen().catch(() => undefined)
    }
  }, [])
  return (
    <div ref={root} className="viewer-page__present" tabIndex={-1} role="dialog" aria-modal>
      {children}
      <div className="viewer-page__present-hint">
        <span>Esc to leave</span>
        <IconButton label="Leave presentation" variant="invisible" size="icon" onClick={onExit}>
          <X aria-hidden size={16} />
        </IconButton>
      </div>
    </div>
  )
}

export function ViewerPage<T>({
  query,
  bar,
  banners,
  canvas,
  panels,
  panel,
  onPanelChange,
  presenting = false,
  onPresentingChange,
  loading,
  failed,
  notFound,
  children,
}: ViewerPageProps<T>) {
  if (query.isPending) return <PageSkeleton kind="detail" label={loading} />
  if (query.isError) {
    if (isNotFound(query.error)) return <>{notFound}</>
    return failed !== undefined ? <>{failed}</> : null
  }
  const entity = query.data as T
  const head = bar(entity)
  const tabs = panels?.(entity) ?? []
  const active = tabs.find((t) => t.value === panel) ?? null
  const shown = canvas(entity)
  const notices = banners?.(entity)
  const toggle = (value: string) => onPanelChange(panel === value ? null : value)
  return (
    <div className="viewer-page">
      <header className="viewer-page__bar">
        <IconButton label={head.back.label} variant="invisible" size="icon" asChild>
          <AppLink href={head.back.href}>
            <ArrowLeft aria-hidden size={18} />
          </AppLink>
        </IconButton>
        <div className="viewer-page__title">
          {head.lead}
          <h1 className="viewer-page__name" title={head.title}>
            {head.title}
          </h1>
          {head.marks && <div className="viewer-page__marks">{head.marks}</div>}
        </div>
        <div className="viewer-page__actions">
          {head.secondaryAction && (
            <span className="viewer-page__wide">{head.secondaryAction}</span>
          )}
          {tabs.map((t) => (
            <span key={t.value} className={t.wideOnly ? 'viewer-page__wide' : undefined}>
              <IconButton
                label={t.count ? `${t.label}, ${t.count}` : t.label}
                variant="invisible"
                size="icon"
                aria-pressed={panel === t.value}
                className="viewer-page__toggle"
                onClick={() => toggle(t.value)}
              >
                {t.icon}
                {t.count ? (
                  <Badge
                    variant="pill"
                    color="blue-inverse"
                    className="viewer-page__count"
                    aria-hidden
                  >
                    {t.count}
                  </Badge>
                ) : null}
              </IconButton>
            </span>
          ))}
          {head.present && onPresentingChange && (
            <span className="viewer-page__wide">
              <IconButton
                label="Present"
                variant="invisible"
                size="icon"
                onClick={() => onPresentingChange(true)}
              >
                <Presentation aria-hidden size={18} />
              </IconButton>
            </span>
          )}
          {head.primaryAction && (
            <span className="viewer-page__wide viewer-page__primary">{head.primaryAction}</span>
          )}
          {head.menu && head.menu.length > 0 && (
            <OverflowMenu label={head.menuLabel ?? 'More actions'} items={head.menu} />
          )}
        </div>
      </header>
      <div className="viewer-page__body">
        <div className="viewer-page__stage">
          {notices && <div className="viewer-page__banners">{notices}</div>}
          <div className="viewer-page__canvas">{shown}</div>
        </div>
        {active && (
          <aside className="viewer-page__panel" aria-label={active.label}>
            <SidePanel
              docked
              open
              onOpenChange={(open) => !open && onPanelChange(null)}
              title={active.label}
              tabs={{
                label: 'Panel',
                value: active.value,
                onChange: (value) => onPanelChange(value),
                items: tabs.map((t) => ({
                  value: t.value,
                  label: t.count ? (
                    <>
                      {t.label} <span className="viewer-page__tab-count">{t.count}</span>
                    </>
                  ) : (
                    t.label
                  ),
                })),
              }}
              footer={active.footer}
            >
              {active.body}
            </SidePanel>
          </aside>
        )}
      </div>
      {presenting && onPresentingChange && (
        <Present onExit={() => onPresentingChange(false)}>{shown}</Present>
      )}
      {children}
    </div>
  )
}
