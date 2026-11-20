import { searchFlag, stringifySearch } from '../../searchParams'
import { DEFAULT_LEVELS, clampLevels } from './chartLevels'

export const PEOPLE_PATH = '/people'

export const PEOPLE_VIEW_IDS = ['chart', 'list'] as const
export type PeopleViewId = (typeof PEOPLE_VIEW_IDS)[number]

export const DEFAULT_PEOPLE_VIEW: PeopleViewId = 'chart'

export const DEFAULT_PEOPLE_GROUP: PeopleGroup = 'my_unit'

export const PEOPLE_GROUPS = [
  'my_unit',
  'leads',
  'agents',
  'operations',
  'coverage',
  'needs_fixing',
  'access_group',
] as const
export type PeopleGroup = (typeof PEOPLE_GROUPS)[number]

export const PEOPLE_VIEW_LABELS: Record<PeopleViewId, string> = {
  chart: 'Org chart',
  list: 'List',
}

export const NOT_IN_DIRECTORY_PARAM = '!outside'

export const NOT_IN_DIRECTORY = 'Not in the directory'

export const PEOPLE_VIEW_STORAGE_KEY = 'agnes.people.view'

export interface PeopleSearch {
  view?: PeopleViewId
  q?: string
  agents?: false
  focus?: string
  from?: string
  levels?: number
  unit?: string
  group?: PeopleGroup
  access_group?: string
  person?: string
  agent?: string
  unit_panel?: string
  lines?: string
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
  return (
    !isView(raw.view) ||
    raw.show !== undefined ||
    raw.layout !== undefined ||
    raw.find !== undefined ||
    searchFlag(raw.agents) ||
    (raw.group !== undefined && groupOf(raw.group) === undefined) ||
    (raw.view === 'list' && (raw.group === 'needs_fixing' || raw.group === 'access_group')) ||
    (text(raw.access_group) !== undefined && raw.group !== 'access_group') ||
    (raw.view === 'chart' && raw.unit === NOT_IN_DIRECTORY_PARAM)
  )
}

const agentsOff = (value: unknown): boolean =>
  value === false || value === 0 || value === '0' || value === 'false'

export function parsePeopleSearch(raw: Record<string, unknown>): PeopleSearch {
  const legacyGroup = groupOf(raw.view)
  const legacyFocus = raw.layout === 'list' && (text(raw.focus) || text(raw.from)) !== undefined
  const legacyList =
    legacyGroup !== undefined ||
    raw.view === 'everyone' ||
    raw.view === 'units' ||
    (raw.layout === 'list' && !legacyFocus)
  const accessGroup = text(raw.access_group)
  const group = groupOf(raw.group) ?? legacyGroup ?? (accessGroup ? 'access_group' : undefined)
  const levels =
    typeof raw.levels === 'number' || typeof raw.levels === 'string'
      ? clampLevels(Number(raw.levels))
      : DEFAULT_LEVELS
  const view = isView(raw.view)
    ? raw.view
    : legacyList
      ? 'list'
      : raw.layout === 'focus'
        ? 'chart'
        : undefined
  return {
    ...(view && { view }),
    ...(text(raw.q) && { q: text(raw.q) }),
    ...(agentsOff(raw.agents) && { agents: false as const }),
    ...(text(raw.focus) && { focus: text(raw.focus) }),
    ...(text(raw.from) && { from: text(raw.from) }),
    ...(levels !== DEFAULT_LEVELS && { levels }),
    ...(text(raw.unit) && { unit: text(raw.unit) }),
    ...(group && { group }),
    ...(accessGroup && { access_group: accessGroup }),
    ...(text(raw.person) && { person: text(raw.person) }),
    ...(text(raw.agent) && { agent: text(raw.agent) }),
    ...(text(raw.unit_panel) && { unit_panel: text(raw.unit_panel) }),
    ...(text(raw.lines) && { lines: text(raw.lines) }),
  }
}

export const agentsShown = (search: PeopleSearch): boolean => search.agents !== false

export function resolvePeopleView(
  search: PeopleSearch,
  stored: PeopleViewId | undefined,
  narrow: boolean,
): PeopleViewId {
  if (search.view) return search.view
  if (search.from || search.focus) return 'chart'
  if (narrow) return 'list'
  return stored ?? DEFAULT_PEOPLE_VIEW
}

export function peopleHref(search: PeopleSearch, view: PeopleViewId): string {
  const next: Record<string, unknown> = { view }
  Object.assign(next, search, { view })
  if (search.agents === false) next.agents = '0'
  if (search.view && search.view !== view) delete next.q
  if (view === 'chart' && next.unit === NOT_IN_DIRECTORY_PARAM) delete next.unit
  if (view === 'list' && (next.group === 'needs_fixing' || next.group === 'access_group'))
    delete next.group
  if (view === 'list' || next.group !== 'access_group') delete next.access_group
  return PEOPLE_PATH + stringifySearch(next)
}

function panelHref(
  search: PeopleSearch,
  view: PeopleViewId,
  pick: { person: string } | { agent: string } | { unit_panel: string } | undefined,
): string {
  const rest: PeopleSearch = { ...search }
  delete rest.person
  delete rest.agent
  delete rest.unit_panel
  delete rest.lines
  return peopleHref({ ...rest, ...pick }, view)
}

export const personPanelHref = (
  search: PeopleSearch,
  view: PeopleViewId,
  person: string | undefined,
): string => panelHref(search, view, person ? { person } : undefined)

export const agentPanelHref = (
  search: PeopleSearch,
  view: PeopleViewId,
  agent: string | undefined,
): string => panelHref(search, view, agent ? { agent } : undefined)

export const unitPanelHref = (
  search: PeopleSearch,
  view: PeopleViewId,
  unit: string | undefined,
): string => panelHref(search, view, unit ? { unit_panel: unit } : undefined)

export function peopleCanonicalHref(
  raw: Record<string, unknown>,
  stored: PeopleViewId | undefined,
  narrow: boolean,
): string {
  const search = parsePeopleSearch(raw)
  const landing = Object.keys(raw).length === 0
  return peopleHref(
    landing ? { ...search, group: DEFAULT_PEOPLE_GROUP } : search,
    resolvePeopleView(search, stored, narrow),
  )
}

export const unitListHref = (param: string): string => peopleHref({ unit: param }, 'list')

export const chartFocusHref = (focus: string, extra: PeopleSearch = {}): string =>
  peopleHref({ ...extra, focus }, 'chart')

export const chartFromHref = (from: string): string => peopleHref({ from }, 'chart')

export const chartGroupHref = (id: string): string =>
  peopleHref({ group: 'access_group', access_group: id }, 'chart')
