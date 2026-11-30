import { useEffect, useState } from 'react'
import { AppLink } from '../patterns/AppLink'
import { AgnesIcon } from '../patterns/icons/AgnesIcon'
import { itemIsActive } from '../features/app-menu/model'
import type { AppMenuSection } from '../features/app-menu/types'

const COLLAPSED_KEY = 'agnes.rail.app-menu.collapsed.'

function readCollapsed(slug: string): boolean {
  try {
    return localStorage.getItem(COLLAPSED_KEY + slug) === '1'
  } catch {
    return false
  }
}

function writeCollapsed(slug: string, collapsed: boolean) {
  try {
    if (collapsed) localStorage.setItem(COLLAPSED_KEY + slug, '1')
    else localStorage.removeItem(COLLAPSED_KEY + slug)
  } catch {
    return
  }
}

interface RailAppMenuProps {
  sections: AppMenuSection[]
  pathname: string
  searchStr: string
}

export function RailAppMenu({ sections, pathname, searchStr }: RailAppMenuProps) {
  useEffect(() => {
    document
      .querySelector('.rail-app-shortcuts [data-app-menu-item][aria-current="page"]')
      ?.scrollIntoView?.({ block: 'nearest' })
  }, [pathname, searchStr, sections])
  return (
    <>
      {sections.map((section) => (
        <RailAppMenuSection
          key={section.app_slug}
          section={section}
          pathname={pathname}
          searchStr={searchStr}
        />
      ))}
    </>
  )
}

function RailAppMenuSection({
  section,
  pathname,
  searchStr,
}: {
  section: AppMenuSection
  pathname: string
  searchStr: string
}) {
  const [collapsed, setCollapsed] = useState(() => readCollapsed(section.app_slug))
  const bodyId = `rail-app-menu-${section.app_slug}`
  const toggle = () => {
    const next = !collapsed
    setCollapsed(next)
    writeCollapsed(section.app_slug, next)
  }
  return (
    <div
      className={`rail-nav rail-nav-pinned rail-chatsec${collapsed ? ' is-collapsed' : ''}`}
      role="group"
      aria-label={section.label}
      data-app-menu={section.app_slug}
    >
      <div className="rail-pinned-hd">
        <button
          type="button"
          className="rail-chatsec-toggle"
          aria-expanded={!collapsed}
          aria-controls={bodyId}
          onClick={toggle}
        >
          {section.label}
          <svg className="rail-chatsec-chev" viewBox="0 0 24 24" fill="none" aria-hidden="true">
            <path
              d="m6 9 6 6 6-6"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </svg>
        </button>
      </div>
      <div className="rail-chatsec-body" id={bodyId}>
        {section.items.map((item) => {
          const on = itemIsActive(section, item, pathname, searchStr)
          return (
            <AppLink
              key={item.tab_id}
              href={item.href}
              className={on ? 'rail-i on' : 'rail-i'}
              aria-current={on ? 'page' : undefined}
              aria-label={item.label}
              title={item.label}
              data-app-menu-item={item.tab_id}
            >
              <AgnesIcon name="metrics" active={on} />
              <span className="rail-i-label">{item.label}</span>
            </AppLink>
          )
        })}
      </div>
    </div>
  )
}
