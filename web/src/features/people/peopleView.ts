import { searchFlag, stringifySearch } from '../../searchParams'
import { DEFAULT_LEVELS, clampLevels } from './chartLevels'

export const PEOPLE_PATH = '/people'

export const PEOPLE_VIEW_IDS = ['chart', 'list', 'units'] as const
export type PeopleViewId = (typeof PEOPLE_VIEW_IDS)[number]

export const DEFAULT_PEOPLE_VIEW: PeopleViewId = 'list'

export const PEOPLE_GROUPS = ['my_unit', 'leads', 'agents'] as const
export type PeopleGroup = (typeof PEOPLE_GROUPS)[number]

export const PEOPLE_VIEW_LABELS: Record<PeopleViewId, string> = {
  chart: 'Reporting lines',
  list: 'Everyone',
  units: 'Units',
}

export const NOT_IN_DIRECTORY_PARAM = '!outside'

export const PEOPLE_VIEW_STORAGE_KEY = 'agnes.people.view'

export interface PeopleSearch {
  view?: PeopleViewId
  q?: string
  agents?: true
  focus?: string
  from?: string
  levels?: number
  layout?: 'chart' | 'focus'
  unit?: string
  find?: string
  group?: PeopleGroup
}

const text = (value: unknown): string | undefined =>
  typeof value === 'string' && value.trim() !== '' ? value : undefined

const isView = (value: unknown): value is PeopleViewId =>
  PEOPLE_VIEW_IDS.some((view) => view === value)

const groupOf = (value: unknown): PeopleGroup | undefined =>
  PEOPLE_GROUPS.find((group) => group === value)

export function readStoredView(): PeopleViewId | undefined {
  try {
    const stored = localStorage.getItem(PEOPLE_VIEW_STORAGE_KEY)
    return isView(stored) ? stored : undefined
  } catch {
    return undefined
  }
}

export function writeStoredView(view: PeopleViewId): void {
  try {
    localStorage.setItem(PEOPLE_VIEW_STORAGE_KEY, view)
  } catch {
    return
  }
}

export function isLegacyPeopleSearch(raw: Record<string, unknown>): boolean {
  return !isView(raw.view) || raw.show !== undefined || raw.layout === 'list'
}

export function parsePeopleSearch(raw: Record<string, unknown>): PeopleSearch {
  const legacyGroup = groupOf(raw.view)
  const legacyFocus = raw.layout === 'list' && (text(raw.focus) || text(raw.from)) !== undefined
  const legacyList =
    legacyGroup !== undefined || raw.view === 'everyone' || (raw.layout === 'list' && !legacyFocus)
  const group = groupOf(raw.group) ?? legacyGroup
  const agents = searchFlag(raw.agents) || raw.show === 'agents'
  const levels =
    typeof raw.levels === 'number' || typeof raw.levels === 'string'
      ? clampLevels(Number(raw.levels))
      : DEFAULT_LEVELS
  const view = isView(raw.view) ? raw.view : legacyList ? 'list' : undefined
  const layout =
    raw.layout === 'chart' || raw.layout === 'focus'
      ? raw.layout
      : legacyFocus
        ? 'focus'
        : undefined
  return {
    ...(view && { view }),
    ...(text(raw.q) && { q: text(raw.q) }),
    ...(agents && { agents: true as const }),
    ...(text(raw.focus) && { focus: text(raw.focus) }),
    ...(text(raw.from) && { from: text(raw.from) }),
    ...(levels !== DEFAULT_LEVELS && { levels }),
    ...(layout && { layout }),
    ...(text(raw.unit) && { unit: text(raw.unit) }),
    ...(text(raw.find) && { find: text(raw.find) }),
    ...(group && { group }),
  }
}

export function resolvePeopleView(
  search: PeopleSearch,
  stored: PeopleViewId | undefined,
): PeopleViewId {
  if (search.view) return search.view
  if (search.from || search.focus) return 'chart'
  return stored ?? DEFAULT_PEOPLE_VIEW
}

export function peopleHref(search: PeopleSearch, view: PeopleViewId): string {
  const next: Record<string, unknown> = { view }
  Object.assign(next, search, { view })
  if (search.view && search.view !== view) {
    delete next.q
    delete next.find
    if (next.unit === NOT_IN_DIRECTORY_PARAM) delete next.unit
  }
  return PEOPLE_PATH + stringifySearch(next)
}

export function peopleCanonicalHref(
  raw: Record<string, unknown>,
  stored: PeopleViewId | undefined,
): string {
  const search = parsePeopleSearch(raw)
  return peopleHref(search, resolvePeopleView(search, stored))
}

export const unitsViewHref = (param: string): string => peopleHref({ unit: param }, 'units')

export const chartFocusHref = (focus: string, extra: PeopleSearch = {}): string =>
  peopleHref({ ...extra, focus }, 'chart')

export const chartFromHref = (from: string): string => peopleHref({ from }, 'chart')
