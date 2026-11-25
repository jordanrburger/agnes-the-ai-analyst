import type { Middleware } from 'openapi-fetch'
import { loginHref } from '../routeGate'
import { noticeVersion } from './newVersion'

type Leave = (href: string) => void

const watch: { leave: Leave | null; left: boolean } = { leave: null, left: false }

export function watchSessionExpiry(leave: Leave): void {
  watch.leave = leave
  watch.left = false
}

const sameOrigin = (response: Response) =>
  !response.url || new URL(response.url).origin === window.location.origin

function expired(response: Response, headers: Headers): void {
  if (!watch.leave || watch.left || response.status !== 401) return
  if (headers.has('Authorization') || !sameOrigin(response)) return
  watch.left = true
  watch.leave(loginHref(window.location.pathname, window.location.search))
}

export const sessionExpiry: Middleware = {
  onResponse: ({ request, response }) => {
    expired(response, request.headers)
    return undefined
  },
}

export async function sessionFetch(
  input: RequestInfo | URL,
  init?: RequestInit,
): Promise<Response> {
  const response = await fetch(input, init)
  expired(
    response,
    new Headers(init?.headers ?? (input instanceof Request ? input.headers : undefined)),
  )
  noticeVersion(response)
  return response
}
