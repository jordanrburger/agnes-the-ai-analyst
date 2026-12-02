import type { Place } from './state'

export const ALL_ARTIFACTS_HREF = '/artifacts?view=all'

export type HomePlace = Extract<Place, 'all' | 'mine' | 'shared' | 'recent' | 'instance'>

const HOME_PLACES: readonly HomePlace[] = ['all', 'mine', 'shared', 'recent', 'instance']

const storageKey = (me: string | null) => `agnes.artifacts-filters.place.${me ?? 'anonymous'}`

export const isHomePlace = (place: Place): place is HomePlace =>
  (HOME_PLACES as readonly Place[]).includes(place)

export function readRememberedPlace(me: string | null): HomePlace | null {
  try {
    const raw = window.localStorage.getItem(storageKey(me))
    return HOME_PLACES.find((place) => place === raw) ?? null
  } catch {
    return null
  }
}

export function rememberPlace(me: string | null, place: HomePlace): void {
  try {
    window.localStorage.setItem(storageKey(me), place)
  } catch {
    return
  }
}

export function returnPlace(
  remembered: HomePlace | null,
  { isAdmin, recentlyOpened }: { isAdmin: boolean; recentlyOpened: boolean },
): Exclude<HomePlace, 'all'> | null {
  if (!remembered || remembered === 'all') return null
  if (remembered === 'instance' && !isAdmin) return null
  if (remembered === 'recent' && !recentlyOpened) return null
  return remembered
}
