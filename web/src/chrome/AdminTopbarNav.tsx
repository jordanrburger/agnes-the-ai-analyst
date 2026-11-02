import { Fragment, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import type { Nav } from '../bootstrap'
import { AppLink } from '../patterns/AppLink'
import { rememberGroup, storedOpenGroup, useAdminNavScroll } from './adminNavState'
import { adminActiveHref, adminActiveSection, adminHomeActive } from './railActive'
import { UiIcon } from './railIcons'

type AdminNav = NonNullable<Nav['admin']>

const DOCS_GROUP = 'docs'

const linkClass = (...parts: Array<string | false>) => parts.filter(Boolean).join(' ')

function revealBody(area: HTMLElement, bodyId: string) {
  const body = document.getElementById(bodyId)
  const toggle = body?.previousElementSibling
  if (!body || !toggle || body.hidden || !area.contains(body)) return
  const box = area.getBoundingClientRect()
  const overflow = body.getBoundingClientRect().bottom - box.bottom + 8
  if (overflow <= 0) return
  const room = toggle.getBoundingClientRect().top - box.top
  const still = window.matchMedia('(prefers-reduced-motion: reduce)').matches
  area.scrollBy({ top: Math.max(0, Math.min(overflow, room)), behavior: still ? 'auto' : 'smooth' })
}

export function AdminTopbarNav({
  admin,
  instance,
  path,
}: {
  admin: AdminNav
  instance: string
  path: string
}) {
  const activeHref = adminActiveHref(admin, path)
  const activeSection = adminActiveSection(admin, path)
  const activeGroup = admin.sections.some((s) => s.key === activeSection && !s.href)
    ? activeSection
    : null
  const homeOn = adminHomeActive(path)
  const [openGroup, setOpenGroup] = useState<string | null>(() => activeGroup ?? storedOpenGroup())
  const scroller = useRef<HTMLDivElement>(null)
  const reveal = useRef<string | null>(null)

  useEffect(() => {
    setOpenGroup(activeGroup ?? storedOpenGroup())
  }, [activeGroup, activeSection])

  useLayoutEffect(() => {
    const area = scroller.current
    if (!area || !openGroup || reveal.current !== openGroup) return
    reveal.current = null
    revealBody(area, `admin-nav-body-${openGroup}`)
  }, [openGroup])

  useAdminNavScroll(scroller, openGroup)

  const toggle = (key: string) => {
    const willOpen = openGroup !== key
    reveal.current = willOpen ? key : null
    setOpenGroup(willOpen ? key : null)
    rememberGroup(key, willOpen)
  }

  const group = (key: string, icon: string, label: string, links: ReactNode) => {
    const open = openGroup === key
    const bodyId = `admin-nav-body-${key}`
    return (
      <div className={linkClass('admin-nav__group', open && 'is-open')} data-admin-nav-group={key}>
        <button
          type="button"
          className="admin-nav__group-hd"
          data-admin-nav-toggle
          aria-expanded={open}
          aria-controls={bodyId}
          onClick={() => toggle(key)}
        >
          <UiIcon name={icon} size={16} className="admin-nav__dest-ico" />
          <span className="admin-nav__group-txt">{label}</span>
          <UiIcon name="chevron" size={13} className="admin-nav__group-chev" />
        </button>
        <div className="admin-nav__group-body" data-admin-nav-body id={bodyId} hidden={!open}>
          {links}
        </div>
      </div>
    )
  }

  return (
    <aside
      className="admin-nav"
      aria-label="Admin sections"
      data-admin-nav
      data-active-section={activeSection ?? ''}
    >
      <div className="admin-nav__head admin-nav__head--mode">
        <span className="admin-nav__title">Admin</span>
        {instance ? (
          <span className="admin-nav__instance" title={instance}>
            {instance}
          </span>
        ) : null}
      </div>
      <p className="admin-nav__sub">Changes here apply to the whole instance.</p>
      <div className="admin-nav__sections" data-admin-nav-scroll ref={scroller}>
        <AppLink
          className={linkClass('admin-nav__link admin-nav__link--home', homeOn && 'is-active')}
          href={admin.home.href}
          aria-current={homeOn ? 'page' : undefined}
        >
          {admin.home.label}
        </AppLink>
        {admin.sections.map((section) => {
          const current = section.key === activeSection
          const divider = section.divider_before ? (
            <div className="admin-nav__divider" aria-hidden="true">
              <span>{section.divider_before}</span>
            </div>
          ) : null
          if (section.href) {
            return (
              <Fragment key={section.key}>
                {divider}
                <AppLink
                  className={linkClass(
                    'admin-nav__link admin-nav__link--dest',
                    current && 'is-active',
                  )}
                  href={section.href}
                  aria-current={current ? 'page' : undefined}
                >
                  <UiIcon name={section.icon} size={16} className="admin-nav__dest-ico" />
                  <span>{section.label}</span>
                </AppLink>
              </Fragment>
            )
          }
          return (
            <Fragment key={section.key}>
              {divider}
              {group(
                section.key,
                section.icon,
                section.label,
                section.items.map((item) => {
                  const on = item.href === activeHref
                  return (
                    <AppLink
                      key={item.href}
                      className={linkClass(
                        'admin-nav__link',
                        !!item.gloss && 'admin-nav__link--glossed',
                        on && 'is-active',
                      )}
                      href={item.href}
                      aria-current={on ? 'page' : undefined}
                    >
                      {item.gloss ? (
                        <>
                          <span className="admin-nav__label">{item.label}</span>
                          <span className="admin-nav__gloss">{item.gloss}</span>
                        </>
                      ) : (
                        item.label
                      )}
                    </AppLink>
                  )
                }),
              )}
            </Fragment>
          )
        })}
      </div>
      <div className="admin-nav__docs">
        {group(
          DOCS_GROUP,
          'doc',
          'API docs',
          admin.docs.map((doc) => (
            <a key={doc.href} className="admin-nav__link admin-nav__link--doc" href={doc.href}>
              <span>{doc.label}</span>
              <span className="admin-nav__doc-out" aria-hidden="true">
                ↗
              </span>
            </a>
          )),
        )}
      </div>
    </aside>
  )
}
