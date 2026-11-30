import { useState } from 'react'
import { CheckIcon } from '@keboola/design/icons'
import { AppLink } from '../patterns/AppLink'
import { OverflowMenu, type OverflowMenuItem } from '../patterns/OverflowMenu'
import { AgnesIcon } from '../patterns/icons/AgnesIcon'
import { itemIsActive } from '../features/app-menu/model'
import type { AppMenuItem, AppMenuSection } from '../features/app-menu/types'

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
  iconMode: boolean
  pinnedTabs?: ReadonlySet<string>
}

export function RailAppMenu({
  sections,
  pathname,
  searchStr,
  iconMode,
  pinnedTabs,
}: RailAppMenuProps) {
  return (
    <>
      {sections.map((section) =>
        iconMode ? (
          <RailAppMenuButton
            key={section.app_slug}
            section={section}
            pathname={pathname}
            searchStr={searchStr}
          />
        ) : (
          <RailAppMenuSection
            key={section.app_slug}
            section={section}
            pathname={pathname}
            searchStr={searchStr}
            pinnedTabs={pinnedTabs}
          />
        ),
      )}
    </>
  )
}

function pageMenuItems(
  section: AppMenuSection,
  pages: AppMenuItem[],
  pathname: string,
  searchStr: string,
): OverflowMenuItem[] {
  return pages.map((item) => {
    const on = itemIsActive(section, item, pathname, searchStr)
    return {
      label: item.label,
      href: item.href,
      current: on,
      icon: on ? (
        <CheckIcon aria-hidden size={16} />
      ) : (
        <span aria-hidden="true" className="tw:size-4 tw:shrink-0" />
      ),
    }
  })
}

function morePages(section: AppMenuSection, pathname: string, searchStr: string) {
  const more = section.more ?? []
  if (more.length === 0) return null
  return pageMenuItems(section, more, pathname, searchStr)
}

function RailAppMenuButton({
  section,
  pathname,
  searchStr,
}: {
  section: AppMenuSection
  pathname: string
  searchStr: string
}) {
  const pages = [...section.items, ...(section.more ?? [])]
  const on = pages.some((item) => itemIsActive(section, item, pathname, searchStr))
  const every = morePages(section, pathname, searchStr)
  const items: OverflowMenuItem[] = [
    ...pageMenuItems(section, section.items, pathname, searchStr).map((item, index) =>
      index === 0 ? { ...item, heading: section.label } : item,
    ),
    ...(every ? [{ label: 'More pages', items: every, separator: true }] : []),
  ]
  return (
    <div className="rail-nav rail-app-menu-button" data-app-menu={section.app_slug}>
      <OverflowMenu
        label={section.label}
        items={items}
        side="right"
        align="start"
        trigger={
          <button
            type="button"
            className={on ? 'rail-i on' : 'rail-i'}
            aria-label={`${section.label} pages`}
            aria-current={on ? 'page' : undefined}
            title={section.label}
            data-app-menu-trigger={section.app_slug}
          >
            <AgnesIcon name="folder" active={on} />
            <span className="rail-i-label">{section.label}</span>
          </button>
        }
      />
    </div>
  )
}

function RailAppMenuSection({
  section,
  pathname,
  searchStr,
  pinnedTabs,
}: {
  section: AppMenuSection
  pathname: string
  searchStr: string
  pinnedTabs?: ReadonlySet<string>
}) {
  const [collapsed, setCollapsed] = useState(() => readCollapsed(section.app_slug))
  const bodyId = `rail-app-menu-${section.app_slug}`
  const toggle = () => {
    const next = !collapsed
    setCollapsed(next)
    writeCollapsed(section.app_slug, next)
  }
  const isOn = (item: AppMenuItem) => itemIsActive(section, item, pathname, searchStr)
  const elsewhere =
    (section.more ?? []).find(
      (item) => isOn(item) && !pinnedTabs?.has(`${section.app_slug}\n${item.tab_id}`),
    ) ?? null
  const current = section.items.find(isOn) ?? elsewhere
  const rows = collapsed
    ? current
      ? [current]
      : []
    : elsewhere
      ? [...section.items, elsewhere]
      : section.items
  const every = morePages(section, pathname, searchStr)
  return (
    <div
      className={`rail-nav rail-nav-pinned rail-chatsec rail-app-menu${collapsed ? ' is-collapsed' : ''}`}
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
        {rows.map((item) => {
          const on = isOn(item)
          return (
            <AppLink
              key={item.tab_id}
              href={item.href}
              className={on ? 'rail-i rail-app-menu-item on' : 'rail-i rail-app-menu-item'}
              aria-current={on ? 'page' : undefined}
              title={item.label}
              data-app-menu-item={item.tab_id}
            >
              <span className="rail-app-menu-indent" aria-hidden="true" />
              <span className="rail-i-label">{item.label}</span>
            </AppLink>
          )
        })}
        {!collapsed && every && (
          <OverflowMenu
            label={`More ${section.label} pages`}
            items={every}
            side="right"
            align="start"
            trigger={
              <button
                type="button"
                className="rail-i rail-app-menu-item rail-app-menu-more"
                data-app-menu-more={section.app_slug}
              >
                <span className="rail-app-menu-indent" aria-hidden="true" />
                <span className="rail-i-label">More pages…</span>
              </button>
            }
          />
        )}
      </div>
    </div>
  )
}
