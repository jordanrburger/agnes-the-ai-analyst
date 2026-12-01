import type { NavPin } from '../nav-pins/types'
import type { AppMenuItem, AppMenuSection } from './types'

export const APP_MENU_KEY = ['app-menu'] as const
export const APP_MENU_LABEL_MAX = 40
export const APP_MENU_MAX_ITEMS = 12

export function appViewPath(slug: string): string {
  return `/apps/view/${encodeURIComponent(slug)}`
}

export function itemIsActive(
  section: AppMenuSection,
  item: AppMenuItem,
  pathname: string,
  searchStr: string,
): boolean {
  if (pathname !== appViewPath(section.app_slug)) return false
  const tab = new URLSearchParams(searchStr).get('tab')
  return tab === item.tab_id || (tab !== null && (item.aliases ?? []).includes(tab))
}

export function sectionOf(
  sections: readonly AppMenuSection[] | undefined,
  slug: string,
): AppMenuSection | null {
  return sections?.find((section) => section.app_slug === slug) ?? null
}

export function moveItem<T>(list: readonly T[], from: number, to: number): T[] {
  const next = [...list]
  const [item] = next.splice(from, 1)
  if (item === undefined) return next
  next.splice(to, 0, item)
  return next
}

export function sectionTabIds(section: AppMenuSection): string[] {
  return [...section.items.map((item) => item.tab_id), ...(section.covers ?? [])]
}

export function pinsBesideSections(
  pins: readonly NavPin[],
  sections: readonly AppMenuSection[],
): NavPin[] {
  const listed = new Set(
    sections.flatMap((section) => sectionTabIds(section).map((id) => `${section.app_slug}\n${id}`)),
  )
  return pins.filter(
    (pin) => pin.kind !== 'app_tab' || !listed.has(`${pin.app_slug}\n${pin.tab_id ?? ''}`),
  )
}
