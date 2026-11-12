interface Reloadable {
  reload: () => unknown
}

const ROW_LISTS = ['chat-list', 'pinned-chat-list', 'agent-conversation-list'] as const

const isReloadable = (value: unknown): value is Reloadable =>
  typeof value === 'object' &&
  value !== null &&
  'reload' in value &&
  typeof value.reload === 'function'

export const AGENT_CONVERSATIONS_UPDATED = 'agnes:agent-conversations-updated'

const seam = (host: Window, name: string): Reloadable | null => {
  const value: unknown = Reflect.get(host, name)
  return isReloadable(value) ? value : null
}

export const sameOriginParent = (): Window | null => {
  if (window.parent === window) return null
  try {
    return window.parent.location.origin === window.location.origin ? window.parent : null
  } catch {
    return null
  }
}

export const reloadRail = () => {
  seam(window, 'railChatHistory')?.reload()
  seam(window, 'railAgents')?.reload()
  const parent = sameOriginParent()
  if (!parent) return
  seam(parent, 'railChatHistory')?.reload()
  parent.document.dispatchEvent(new CustomEvent(AGENT_CONVERSATIONS_UPDATED))
}

export const markRailActive = (chatId: string | null) => {
  const newChat = document.getElementById('new-chat')
  newChat?.classList.toggle('on', chatId === null)
  if (chatId === null) newChat?.setAttribute('aria-current', 'page')
  else newChat?.removeAttribute('aria-current')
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

export interface RailChange {
  id: string
  archived: boolean
}

export const RAIL_CHANGE_EVENT = 'agnes:chat-session-changed'

export const railChange = (event: Event): RailChange | null => {
  if (!(event instanceof CustomEvent)) return null
  const detail: unknown = event.detail
  if (typeof detail !== 'object' || detail === null || !('id' in detail)) return null
  if (typeof detail.id !== 'string') return null
  return { id: detail.id, archived: 'archived' in detail && detail.archived === true }
}

export type RailTarget = { kind: 'session'; chatId: string } | { kind: 'new' }

export const railTarget = (event: MouseEvent): RailTarget | null => {
  if (event.defaultPrevented || event.button !== 0) return null
  if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return null
  const target = event.target
  if (!(target instanceof Element)) return null
  const link = target.closest('#new-chat, #rail-history a.cloud-chat-list-link')
  if (!(link instanceof HTMLAnchorElement)) return null
  const url = new URL(link.href, window.location.origin)
  if (url.origin !== window.location.origin || url.pathname !== '/chat') return null
  const keys = [...url.searchParams.keys()]
  if (keys.length === 0) return { kind: 'new' }
  const chatId = url.searchParams.get('session')
  return keys.length === 1 && chatId ? { kind: 'session', chatId } : null
}
