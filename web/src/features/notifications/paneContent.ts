import { matchesTemplate, servedAsSpa, type ServerRoute } from '../../routePattern'
import type { NotificationItem } from './api'
import { panelFor, type PanelSpec } from './panels/panelFor'

export const INBOX_PATH = '/inbox'

export type PaneRoute = ServerRoute & { stylesheets?: string[]; app_screen?: boolean }

export type PaneContent =
  | { kind: 'native'; href: string; stylesheets: string[] }
  | { kind: 'framed'; src: string }
  | { kind: 'panel'; panel: PanelSpec }
  | { kind: 'summary' }

export function localHref(url: string | null | undefined, origin: string): string | null {
  if (!url) return null
  let parsed: URL
  try {
    parsed = new URL(url, origin)
  } catch {
    return null
  }
  if (parsed.origin !== origin) return null
  return parsed.pathname + parsed.search + parsed.hash
}

function routeFor(routes: PaneRoute[], pathname: string): PaneRoute | undefined {
  return (
    routes.find((r) => r.spa && r.path === pathname) ??
    routes.find(
      (r) =>
        r.spa &&
        matchesTemplate(r.path, pathname) &&
        !(r.literal_siblings ?? []).includes(pathname),
    )
  )
}

export function paneContent(
  item: Pick<NotificationItem, 'kind' | 'url' | 'frame_url' | 'target_id'> &
    Partial<Pick<NotificationItem, 'target_type' | 'body'>>,
  routes: PaneRoute[],
  origin: string = window.location.origin,
): PaneContent {
  const panel = panelFor(item)
  if (panel) return { kind: 'panel', panel }
  const href = localHref(item.url, origin)
  if (!href) return { kind: 'summary' }
  const pathname = new URL(href, origin).pathname
  if (pathname === INBOX_PATH) return { kind: 'summary' }
  if (servedAsSpa(routes, pathname)) {
    const route = routeFor(routes, pathname)
    if (route?.app_screen) return { kind: 'summary' }
    return { kind: 'native', href, stylesheets: route?.stylesheets ?? [] }
  }
  const src = localHref(item.frame_url, origin)
  return src ? { kind: 'framed', src } : { kind: 'summary' }
}
