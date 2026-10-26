import { authorizeHref } from '../my-connections/ConnectionCard'

export type SignInResult = 'connected' | 'failed' | 'closed' | 'blocked'

export const SIGN_IN_POLL_MS = 400
export const SIGN_IN_GIVE_UP_MS = 10 * 60_000
const POPUP_FEATURES = 'popup,width=520,height=720'

export function signInOutcome(href: string, origin: string, sourceId: string): SignInResult | null {
  let url: URL
  try {
    url = new URL(href)
  } catch {
    return null
  }
  if (url.origin !== origin || url.pathname.startsWith('/api/')) return null
  if (url.searchParams.get('connect_error')) return 'failed'
  if (url.searchParams.get('connected') === sourceId) return 'connected'
  return null
}

export function signInPopup(sourceId: string, win: Window = window): Promise<SignInResult> {
  const popup = win.open(authorizeHref(sourceId), 'agnes-sign-in', POPUP_FEATURES)
  if (!popup) return Promise.resolve('blocked')
  const started = Date.now()
  return new Promise((resolve) => {
    const finish = (result: SignInResult) => {
      win.clearInterval(timer)
      if (!popup.closed) popup.close()
      win.focus()
      resolve(result)
    }
    const timer = win.setInterval(() => {
      if (popup.closed) {
        finish('closed')
        return
      }
      if (Date.now() - started > SIGN_IN_GIVE_UP_MS) {
        finish('closed')
        return
      }
      let href: string
      try {
        href = popup.location.href
      } catch {
        return
      }
      const outcome = signInOutcome(href, win.location.origin, sourceId)
      if (outcome) finish(outcome)
    }, SIGN_IN_POLL_MS)
  })
}
