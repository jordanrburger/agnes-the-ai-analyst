import type { Middleware } from 'openapi-fetch'
import { loginHref } from '../routeGate'

export function sessionExpiry(leave: (href: string) => void): Middleware {
  let left = false
  return {
    onResponse: ({ response }) => {
      if (response.status !== 401 || left) return undefined
      left = true
      leave(loginHref(window.location.pathname, window.location.search))
      return undefined
    },
  }
}
