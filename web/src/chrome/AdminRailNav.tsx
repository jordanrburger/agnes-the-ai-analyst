import { Fragment, useEffect, useRef, useState } from 'react'
import type { Nav } from '../bootstrap'
import { AppLink } from '../patterns/AppLink'
import { adminActiveHref, adminActiveSection, adminHomeActive } from './railActive'
import { Glyphs, UiIcon } from './railIcons'
import type { useRailMenu } from './useRailMenu'

type AdminNav = NonNullable<Nav['admin']>
type Menu = ReturnType<ReturnType<typeof useRailMenu>['menu']>

const SECTIONS_KEY = 'agnes.adminNav.sections'
const SCROLL_KEY = 'agnes.adminNav.scrollTop'

function storedOpenGroup(): string | null {
  try {
    const parsed: unknown = JSON.parse(localStorage.getItem(SECTIONS_KEY) ?? '{}')
    if (!parsed || typeof parsed !== 'object') return null
    return Object.entries(parsed).find(([, open]) => open === true)?.[0] ?? null
  } catch {
    return null
  }
}

function rememberGroup(key: string, open: boolean) {
  try {
    localStorage.setItem(SECTIONS_KEY, JSON.stringify({ [key]: open }))
  } catch {
    return
  }
}

function Waiting({ count, hint, className }: { count: number; hint?: string; className: string }) {
  if (!count) return null
  return (
    <span className={`rail-i-count rail-admin-waiting${className}`} aria-hidden="true" title={hint}>
      {count < 100 ? count : '99+'}
    </span>
  )
}

const waitingLabel = (label: string, count: number) =>
  count ? `${label} — ${count} waiting for you` : undefined

export function AdminRailNav({
  admin,
  path,
  docsMenu,
}: {
  admin: AdminNav
  path: string
  docsMenu: Menu
}) {
  const activeHref = adminActiveHref(admin, path)
  const activeSection = adminActiveSection(admin, path)
  const homeOn = adminHomeActive(path)
  const [openGroup, setOpenGroup] = useState<string | null>(
    () => activeSection ?? storedOpenGroup(),
  )
  const scroller = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (activeSection) setOpenGroup(activeSection)
  }, [activeSection])

  useEffect(() => {
    const area = scroller.current
    if (!area) return
    const sync = () => {
      area.classList.toggle('is-fade-top', area.scrollTop > 2)
      area.classList.toggle(
        'is-fade-bottom',
        area.scrollTop + area.clientHeight < area.scrollHeight - 2,
      )
    }
    try {
      const saved = parseInt(sessionStorage.getItem(SCROLL_KEY) ?? '0', 10)
      if (saved > 0 && area.scrollHeight > area.clientHeight) area.scrollTop = saved
    } catch {
      area.scrollTop = 0
    }
    const persist = () => {
      sync()
      try {
        sessionStorage.setItem(SCROLL_KEY, String(area.scrollTop))
      } catch {
        return
      }
    }
    sync()
    area.addEventListener('scroll', persist, { passive: true })
    window.addEventListener('resize', sync)
    return () => {
      area.removeEventListener('scroll', persist)
      window.removeEventListener('resize', sync)
    }
  }, [openGroup])

  return (
    <div
      className="rail-nav rail-admin-nav"
      data-admin-nav
      data-active-section={activeSection ?? ''}
    >
      <div className="rail-admin-nav__sections" data-admin-nav-scroll ref={scroller}>
        <AppLink
          className={homeOn ? 'rail-i on' : 'rail-i'}
          href={admin.home.href}
          aria-current={homeOn ? 'page' : undefined}
        >
          <Glyphs.adminHome />
          <span className="rail-i-label">{admin.home.label}</span>
        </AppLink>
        {admin.sections.map((section) => {
          const current = section.key === activeSection
          const waiting = admin.attention[`section:${section.key}`] ?? 0
          const hint = admin.hints[`section:${section.key}`]
          const divider = section.divider_before ? (
            <div className="rail-admin-nav__label">
              <span>{section.divider_before}</span>
            </div>
          ) : null
          if (section.href) {
            return (
              <Fragment key={section.key}>
                {divider}
                <AppLink
                  className={current ? 'rail-i on' : 'rail-i'}
                  href={section.href}
                  aria-current={current ? 'page' : undefined}
                  aria-label={waitingLabel(section.label, waiting)}
                >
                  <UiIcon name={section.icon} size={16} />
                  <span className="rail-i-label">{section.label}</span>
                  <Waiting count={waiting} hint={hint} className="" />
                </AppLink>
              </Fragment>
            )
          }
          const open = openGroup === section.key
          const bodyId = `admin-nav-body-${section.key}`
          return (
            <Fragment key={section.key}>
              {divider}
              <div
                className={open ? 'rail-admin-group is-open' : 'rail-admin-group'}
                data-admin-nav-group={section.key}
              >
                <button
                  type="button"
                  className="rail-i rail-admin-group__hd"
                  data-admin-nav-toggle
                  aria-expanded={open}
                  aria-controls={bodyId}
                  aria-label={waitingLabel(section.label, waiting)}
                  onClick={() => {
                    setOpenGroup(open ? null : section.key)
                    rememberGroup(section.key, !open)
                  }}
                >
                  <UiIcon name={section.icon} size={16} />
                  <span className="rail-i-label">{section.label}</span>
                  <Waiting count={waiting} hint={hint} className=" rail-admin-group__waiting" />
                  <UiIcon name="chevron" size={14} className="rail-admin-group__chev" />
                </button>
                <div
                  className="rail-admin-group__body"
                  data-admin-nav-body
                  id={bodyId}
                  hidden={!open}
                >
                  {section.items.map((item) => {
                    const on = item.href === activeHref
                    const itemWaiting = admin.attention[item.href] ?? 0
                    return (
                      <AppLink
                        key={item.href}
                        className={[
                          'rail-admin-group__link',
                          on ? 'on' : '',
                          itemWaiting ? 'has-waiting' : '',
                        ]
                          .filter(Boolean)
                          .join(' ')}
                        href={item.href}
                        aria-current={on ? 'page' : undefined}
                        aria-label={waitingLabel(item.label, itemWaiting)}
                      >
                        <span className="rail-admin-group__label">{item.label}</span>
                        <Waiting count={itemWaiting} hint={admin.hints[item.href]} className="" />
                      </AppLink>
                    )
                  })}
                </div>
              </div>
            </Fragment>
          )
        })}
      </div>
      <div className={`rail-admin-docs${docsMenu.rootClass}`} id="railDocsMenu">
        <button
          type="button"
          className="rail-i"
          id="railDocsTrigger"
          aria-haspopup="menu"
          aria-controls="railDocsPanel"
          {...docsMenu.trigger}
        >
          <UiIcon name="doc" size={16} />
          <span className="rail-i-label">API docs</span>
          <Glyphs.docsChevron />
        </button>
        <div
          className="rail-help-panel"
          id="railDocsPanel"
          role="menu"
          aria-label="API docs"
          {...docsMenu.panel}
        >
          {admin.docs.map((doc) => (
            <a
              key={doc.href}
              className="rail-help-item"
              role="menuitem"
              href={doc.href}
              target="_blank"
              rel="noopener"
            >
              <span>{doc.label}</span>
              <span className="rail-admin-docs__out" aria-hidden="true">
                ↗
              </span>
              <span className="rail-admin-docs__sr">(opens in a new tab)</span>
            </a>
          ))}
        </div>
      </div>
    </div>
  )
}
