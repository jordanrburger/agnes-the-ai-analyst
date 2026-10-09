import { Badge, Select } from '@keboola/design'
import { useRouter } from '@tanstack/react-router'
import { Fragment, useLayoutEffect, useRef, type ReactNode } from 'react'
import { AppLink } from './AppLink'

export interface SideNavItem {
  id: string
  label: string
  href: string
  /** Something that needs a look here; shown as an amber count, nothing when 0. */
  count?: number
  /** What the count means, read out with it, e.g. "things need attention". */
  countLabel?: string
  /** Starts a new group: a hairline above the item. */
  separated?: boolean
}

export interface SideNavProps {
  /** Small caps title above the items, e.g. "Server config". */
  title: string
  /** What a screen reader calls the list; the title when not given. */
  label?: string
  items: SideNavItem[]
  /** Id of the item for the page shown now. */
  current: string
}

/** The list of sections in a SideNavPage column. On phones it turns into a dropdown. */
export function SideNav({ title, label, items, current }: SideNavProps) {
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
            const target = items.find((i) => i.id === id)
            if (target) router.history.push(target.href)
          }}
        />
      </div>
      <p className="sidenav__title">{title}</p>
      {items.map((i) => (
        <Fragment key={i.id}>
          {i.separated && <hr className="sidenav__sep" />}
          <AppLink
            className="sidenav__item"
            href={i.href}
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
        </Fragment>
      ))}
    </nav>
  )
}

export interface SideNavPageProps {
  /** The column: usually a SideNav. */
  nav: ReactNode
  children: ReactNode
}

/** A page with a secondary sidebar: a full-height column of sections next to the
    content. The column belongs to the app's chrome, not to the page, so it never
    scrolls with the content, and the site footer moves into the content column
    while the page is shown. */
export function SideNavPage({ nav, children }: SideNavPageProps) {
  const footerSlot = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    const footer = document.querySelector('footer.site-footer')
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
