import { Badge, Select, Skeleton } from '@keboola/design'
import { useRouter } from '@tanstack/react-router'
import { Fragment, useLayoutEffect, useRef, type ReactNode } from 'react'
import { AppLink } from './AppLink'

export interface SideNavItem {
  id: string
  label: string
  href?: string
  hint?: string
  count?: number
  countLabel?: string
  separated?: boolean
}

export interface SideNavProps {
  title: string
  label?: string
  items: SideNavItem[]
  current: string
  onSelect?: (id: string) => void
}

export function SideNav({ title, label, items, current, onSelect }: SideNavProps) {
  const router = useRouter()
  return (
    <nav className="sidenav" aria-label={label ?? title}>
      <div className="sidenav__select">
        <Select
          aria-label={`Go to a ${title.toLowerCase()} page`}
          items={items.map((i) => ({
            value: i.id,
            label: i.count ? `${i.label} (${i.count})` : i.label,
          }))}
          value={current}
          onValueChange={(id: string) => {
            if (onSelect) return onSelect(id)
            const target = items.find((i) => i.id === id)
            if (target?.href) router.history.push(target.href)
          }}
        />
      </div>
      <p className="sidenav__title">{title}</p>
      {items.map((i) => (
        <Fragment key={i.id}>
          {i.separated && <hr className="sidenav__sep" />}
          {onSelect ? (
            <button
              type="button"
              className="sidenav__item"
              aria-current={i.id === current ? 'true' : undefined}
              onClick={() => onSelect(i.id)}
            >
              <span className="sidenav__label">
                <span>{i.label}</span>
                {i.hint && <span className="sidenav__hint">{i.hint}</span>}
              </span>
            </button>
          ) : (
            <AppLink
              className="sidenav__item"
              href={i.href ?? '#'}
              aria-current={i.id === current ? 'page' : undefined}
            >
              <span>{i.label}</span>
              {!!i.count && (
                <Badge variant="pill" color="amber-inverse">
                  {i.count}
                  <span className="tw:sr-only"> {i.countLabel ?? 'to look at'}</span>
                </Badge>
              )}
            </AppLink>
          )}
        </Fragment>
      ))}
    </nav>
  )
}

export function SideNavSkeleton({ items = 9 }: { items?: number }) {
  return (
    <div className="sidenav sidenav--pending" aria-hidden="true">
      <div className="sidenav__select">
        <Skeleton height="lg" />
      </div>
      <div className="sidenav__title">
        <Skeleton height="xxs" />
      </div>
      {Array.from({ length: items }, (_, item) => (
        <div className="sidenav__item" key={item}>
          <Skeleton height="xxs" />
        </div>
      ))}
    </div>
  )
}

export interface SideNavPageProps {
  nav: ReactNode
  children: ReactNode
}

export function SideNavPage({ nav, children }: SideNavPageProps) {
  const footerSlot = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    const footer = document.querySelector('footer.site-footer:not(.rail-help-foot)')
    const slot = footerSlot.current
    if (!footer || !slot || slot.contains(footer)) return
    const home = footer.parentNode
    const next = footer.nextSibling
    slot.appendChild(footer)
    return () => {
      if (home?.isConnected) home.insertBefore(footer, next?.parentNode === home ? next : null)
    }
  }, [])
  return (
    <div className="sidenav-page">
      <aside className="sidenav-page__nav">{nav}</aside>
      <div className="sidenav-page__main">
        {children}
        <div className="sidenav-page__footer" ref={footerSlot} />
      </div>
    </div>
  )
}

export function withSideNav(nav: ReactNode, page: ReactNode) {
  return nav ? <SideNavPage nav={nav}>{page}</SideNavPage> : page
}
