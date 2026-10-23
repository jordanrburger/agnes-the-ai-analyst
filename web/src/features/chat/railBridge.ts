interface Reloadable {
  reload: () => unknown
}

const ROW_LISTS = ['chat-list', 'pinned-chat-list', 'agent-conversation-list'] as const

const isReloadable = (value: unknown): value is Reloadable =>
  typeof value === 'object' &&
  value !== null &&
  'reload' in value &&
  typeof value.reload === 'function'

const seam = (name: string): Reloadable | null => {
  const value: unknown = Reflect.get(window, name)
  return isReloadable(value) ? value : null
}

export const reloadRail = () => {
  seam('railChatHistory')?.reload()
  seam('railAgents')?.reload()
}

export const markRailActive = (chatId: string | null) => {
  for (const id of ROW_LISTS) {
    const list = document.getElementById(id)
    if (!list) continue
    for (const row of list.querySelectorAll<HTMLElement>('li[data-id]')) {
      const active = row.dataset.id === chatId
      row.classList.toggle('is-active', active)
      const link = row.querySelector('.cloud-chat-list-link')
      if (active) link?.setAttribute('aria-current', 'page')
      else link?.removeAttribute('aria-current')
    }
  }
}

export const railSessionTarget = (event: MouseEvent): string | null => {
  if (event.defaultPrevented || event.button !== 0) return null
  if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return null
  const target = event.target
  if (!(target instanceof Element)) return null
  const link = target.closest('#rail-history a.cloud-chat-list-link')
  if (!(link instanceof HTMLAnchorElement)) return null
  const url = new URL(link.href, window.location.origin)
  if (url.origin !== window.location.origin || url.pathname !== '/chat') return null
  const keys = [...url.searchParams.keys()]
  return keys.length === 1 && keys[0] === 'session' ? url.searchParams.get('session') : null
}
