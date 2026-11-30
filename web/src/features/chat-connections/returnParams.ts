import { sameOriginParent } from '../chat/railBridge'

export const returnParams = () =>
  new URLSearchParams((sameOriginParent() ?? window).location.search)

const CARRIED_TO_CHAT = ['session', 'connected', 'attached', 'connect_source', 'connect_error']

export const defaultAgentChatPath = (search: string): string => {
  const from = new URLSearchParams(search)
  const to = new URLSearchParams()
  for (const key of CARRIED_TO_CHAT) {
    const value = from.get(key)
    if (value) to.set(key, value)
  }
  const query = to.toString()
  return query ? `/chat?${query}` : '/chat'
}
