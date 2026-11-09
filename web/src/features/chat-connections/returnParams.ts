import { sameOriginParent } from '../chat/railBridge'

export const returnParams = () => new URLSearchParams((sameOriginParent() ?? window).location.search)

export const returnedSource = (sessionId: string): string | null => {
  const params = returnParams()
  if (params.get('session') !== sessionId) return null
  return params.get('connected') || params.get('connect_source') || null
}
