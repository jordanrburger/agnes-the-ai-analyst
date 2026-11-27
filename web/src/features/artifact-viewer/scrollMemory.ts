const PREFIX = 'artifact-viewer:scroll:'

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
