import type { ApiClient } from '../../api/client'
import type { components } from '../../api/schema'
import { unwrap } from '../../api/errors'
import { notificationsApi } from '../notifications/api'
import { syncRailBadge } from '../notifications/railBadge'

type NavWaiting = components['schemas']['NavWaiting']

const SECTION_ATTR = 'data-admin-section'
const BADGE_CLASS = 'rail-admin-waiting'
const GROUP_BADGE_CLASS = 'rail-admin-group__waiting'
export const INBOX_REFRESH_DELAYS_MS = [3000, 10000]

const capped = (count: number): string => (count < 100 ? String(count) : '99+')

function badgeFor(entry: Element, doc: Document): HTMLElement {
  const existing = entry.querySelector<HTMLElement>(`.${BADGE_CLASS}`)
  if (existing) return existing
  const badge = doc.createElement('span')
  badge.className = `rail-i-count ${BADGE_CLASS}`
  if (entry.tagName === 'BUTTON') badge.classList.add(GROUP_BADGE_CLASS)
  badge.setAttribute('aria-hidden', 'true')
  const label = entry.querySelector('.rail-i-label')
  label?.after(badge)
  return badge
}

export function syncAdminNav(nav: readonly NavWaiting[], doc: Document = document): void {
  for (const entry of doc.querySelectorAll(`[${SECTION_ATTR}]`)) {
    const waiting = nav.find((item) => item.section === entry.getAttribute(SECTION_ATTR))
    const name = entry.querySelector('.rail-i-label')?.textContent?.trim() ?? ''
    if (!waiting || waiting.count === 0) {
      entry.querySelector(`.${BADGE_CLASS}`)?.remove()
      entry.removeAttribute('aria-label')
      continue
    }
    const badge = badgeFor(entry, doc)
    badge.textContent = capped(waiting.count)
    badge.title = waiting.label
    entry.setAttribute('aria-label', `${name} — ${waiting.label}`)
  }
}

export async function refreshRail(api: ApiClient, doc: Document = document): Promise<void> {
  const inbox = notificationsApi(api)
  const bell = () =>
    inbox
      .unreadCount()
      .then((counts) => syncRailBadge(counts, doc))
      .catch(() => undefined)
  for (const delay of INBOX_REFRESH_DELAYS_MS) window.setTimeout(() => void bell(), delay)
  if (!doc.querySelector(`[${SECTION_ATTR}]`)) return
  try {
    const overview = await unwrap(api.GET('/api/admin/dashboard/overview'))
    syncAdminNav(overview.nav ?? [], doc)
  } catch {
    return
  }
}
