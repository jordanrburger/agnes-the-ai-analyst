import type { Bootstrap } from './bootstrap'
import { clientNavigation, leavesShell } from './routePattern'

interface History {
  push: (href: string) => void
}

const modified = (event: MouseEvent) =>
  event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey

const HANDLED_IN_PLACE = '[contenteditable]:not([contenteditable="false"]), [data-router-pane]'

export function clientHref(anchor: HTMLAnchorElement, here: URL | Location): string | null {
  if (anchor.hasAttribute('download') || (anchor.target && anchor.target !== '_self')) return null
  if (anchor.closest(HANDLED_IN_PLACE)) return null
  const url = new URL(anchor.href, here.href)
  if (url.origin !== here.origin) return null
  if (url.hash && url.pathname === here.pathname && url.search === here.search) return null
  return url.pathname + url.search + url.hash
}

export function routeLinkClick(event: MouseEvent, bootstrap: Bootstrap, history: History): void {
  if (event.defaultPrevented || modified(event)) return
  const anchor = event.target instanceof Element ? event.target.closest('a[href]') : null
  if (!(anchor instanceof HTMLAnchorElement)) return
  const href = clientHref(anchor, window.location)
  if (
    href === null ||
    leavesShell(bootstrap.routes, bootstrap.route, href, false, clientNavigation(bootstrap))
  )
    return
  event.preventDefault()
  history.push(href)
}
