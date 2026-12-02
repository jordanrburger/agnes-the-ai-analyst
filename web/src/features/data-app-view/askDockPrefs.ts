// What the Ask under an app remembers between visits: how much of the screen
// the bottom dock takes. Placement and the floating window live in the shared
// dock layout (`patterns/agnesDockLayout`); the old per-app floating switch is
// read once so people who popped the chat out keep it popped out.

export const MIN_SHARE = 20
export const MAX_SHARE = 80
export const DEFAULT_SHARE = 45
const SHARE_KEY = 'agnes.app-ask.share'
const LEGACY_MODE_KEY = 'agnes.app-ask.mode'

export function clampShare(value: number): number {
  return Math.min(MAX_SHARE, Math.max(MIN_SHARE, Math.round(value)))
}

export function readShare(): number {
  try {
    const raw = Number(window.localStorage.getItem(SHARE_KEY))
    return Number.isFinite(raw) && raw > 0 ? clampShare(raw) : DEFAULT_SHARE
  } catch {
    return DEFAULT_SHARE
  }
}

export function saveShare(value: number): void {
  try {
    window.localStorage.setItem(SHARE_KEY, String(clampShare(value)))
  } catch {
    return
  }
}

export function readLegacyAskMode(): 'dock' | 'float' {
  try {
    return window.localStorage.getItem(LEGACY_MODE_KEY) === 'float' ? 'float' : 'dock'
  } catch {
    return 'dock'
  }
}
