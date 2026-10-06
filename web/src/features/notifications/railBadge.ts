import { badgeText } from './format'

export function syncRailBadge(count: number, doc: Document = document): void {
  doc.getElementById('rail-collapse-toggle')?.classList.toggle('has-unread', count > 0)
  const row = doc.getElementById('nav-notifications')
  if (!row) return
  row.setAttribute('aria-label', count > 0 ? `Notifications — ${count} unread` : 'Notifications')
  let badge = row.querySelector<HTMLElement>('[data-rail-badge="notifications"]')
  if (count <= 0) {
    badge?.remove()
    return
  }
  if (!badge) {
    badge = doc.createElement('span')
    badge.className = 'rail-i-attn'
    badge.setAttribute('data-rail-badge', 'notifications')
    badge.setAttribute('aria-hidden', 'true')
    row.appendChild(badge)
  }
  badge.textContent = badgeText(count)
}
