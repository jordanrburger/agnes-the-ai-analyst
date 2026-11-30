const PREFIX = 'artifact-viewer:scroll:'
const RESTORE_HOLD_MS = 3000

export interface ScrollPlace {
  artifactId: string
  page: string
}

const keyOf = ({ artifactId, page }: ScrollPlace) => `${PREFIX}${artifactId}:${page}`

export const readScroll = (place: ScrollPlace): number | null => {
  try {
    const raw = window.sessionStorage.getItem(keyOf(place))
    const y = raw === null ? Number.NaN : Number(raw)
    return Number.isFinite(y) && y > 0 ? y : null
  } catch {
    return null
  }
}

export const writeScroll = (place: ScrollPlace, y: number) => {
  try {
    if (Number.isFinite(y) && y > 0)
      window.sessionStorage.setItem(keyOf(place), String(Math.round(y)))
    else window.sessionStorage.removeItem(keyOf(place))
  } catch {
    return
  }
}

export interface RestoreHold {
  y: number
  until: number
}

export const holdRestore = (y: number, now: number): RestoreHold => ({
  y,
  until: now + RESTORE_HOLD_MS,
})

export const keepsRestore = (hold: RestoreHold | null, y: number, now: number) =>
  hold !== null && now < hold.until && Math.abs(y - hold.y) >= 2
