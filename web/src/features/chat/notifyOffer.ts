import { ApiError } from '../../api/errors'

export const LONG_RUN_MS = 45_000
export const NUDGE_DISMISSED_KEY = 'agnes.notify.nudge.dismissed'

export const nudgeIntro = (stillRunning: boolean) =>
  stillRunning
    ? "This one's taking a while. I can notify you the moment it's done — then you're free to switch tabs."
    : "That finished while you were away. I can notify you next time, so you don't have to keep the tab open."

export const verifyErrorCopy = (error: unknown) => {
  const status = error instanceof ApiError ? error.status : 0
  if (status === 429) return 'Too many wrong codes. Wait a few minutes, then try again.'
  if (status === 409) {
    return 'This Telegram chat is linked to another account. Unlink it there, then send /start for a new code.'
  }
  return "That code didn't work — it may have expired. Send /start again for a fresh one."
}

export const nudgeDismissed = () => {
  try {
    return localStorage.getItem(NUDGE_DISMISSED_KEY) === '1'
  } catch {
    return false
  }
}

export const rememberNudgeDismissed = () => {
  try {
    localStorage.setItem(NUDGE_DISMISSED_KEY, '1')
  } catch {
    return
  }
}
