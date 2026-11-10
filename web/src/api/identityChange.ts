import type { QueryClient } from '@tanstack/react-query'

export const IDENTITY_CHANNEL = 'agnes-identity'

const IDENT_COOKIE = /(?:^|;\s*)agnes_ident=([^;]*)/

export const identOf = (cookie: string): string => {
  const value = IDENT_COOKIE.exec(cookie)?.[1]
  return value ? decodeURIComponent(value) : ''
}

const generations = new WeakMap<QueryClient, number>()

export const identityGeneration = (client: QueryClient): number => generations.get(client) ?? 0

export const forgetIdentity = (client: QueryClient): void => {
  generations.set(client, identityGeneration(client) + 1)
  client.removeQueries({ type: 'inactive' })
  void client.resetQueries()
}

const openChannel = (): BroadcastChannel | null => {
  try {
    return new BroadcastChannel(IDENTITY_CHANNEL)
  } catch {
    return null
  }
}

export function watchIdentity(
  client: QueryClient,
  readCookie: () => string = () => document.cookie,
): () => void {
  let ident = identOf(readCookie())
  const forget = () => {
    ident = identOf(readCookie())
    forgetIdentity(client)
  }
  const recheck = () => {
    const current = identOf(readCookie())
    if (current !== ident) forget()
  }
  const channel = openChannel()
  if (channel)
    channel.onmessage = (event: MessageEvent<unknown>) => {
      const data = event.data
      if (typeof data === 'object' && data !== null && 'type' in data && data.type === 'changed')
        forget()
    }
  window.addEventListener('focus', recheck)
  document.addEventListener('visibilitychange', recheck)
  return () => {
    channel?.close()
    window.removeEventListener('focus', recheck)
    document.removeEventListener('visibilitychange', recheck)
  }
}
