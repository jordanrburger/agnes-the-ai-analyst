import { searchFlag, stringifySearch } from '../../searchParams'
import { DEFAULT_LEVELS, clampLevels } from './chartLevels'

export const PEOPLE_PATH = '/people'

export const PEOPLE_VIEW_IDS = ['chart', 'list'] as const
export type PeopleViewId = (typeof PEOPLE_VIEW_IDS)[number]

export const DEFAULT_PEOPLE_VIEW: PeopleViewId = 'chart'

export const DEFAULT_PEOPLE_WHO: PeopleWho = 'mine'

export const PEOPLE_WHO = ['mine', 'unit'] as const
export type PeopleWho = (typeof PEOPLE_WHO)[number]

export const PEOPLE_SHAPES = ['team', 'tree'] as const
export type PeopleShape = (typeof PEOPLE_SHAPES)[number]

export const PEOPLE_HIGHLIGHTS = [
  'leads',
  'agents',
  'groups',
  'questions',
  'gaps',
  'away',
  'fixing',
] as const
export type PeopleHighlight = (typeof PEOPLE_HIGHLIGHTS)[number]

export const MAX_COLOURED_GROUPS = 8

export const GROUPS_NONE = '-'

export const PEOPLE_GROUPS = [
  'my_unit',
  'leads',
  'agents',
  'operations',
  'coverage',
  'needs_fixing',
  'access_group',
  'away',
] as const
export type PeopleGroup = (typeof PEOPLE_GROUPS)[number]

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
  who?: PeopleWho
  unit?: string
  hl?: string
  groups?: string
  person?: string
  agent?: string
  unit_panel?: string
  lines?: string
  shape?: PeopleShape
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

export function highlightsOf(value: unknown): PeopleHighlight[] {
  const parts = Array.isArray(value) ? value : typeof value === 'string' ? value.split(',') : []
  const asked = new Set(parts.map((part) => (typeof part === 'string' ? part.trim() : part)))
  return PEOPLE_HIGHLIGHTS.filter((hl) => asked.has(hl))
}

const hlText = (value: unknown): unknown => (Array.isArray(value) ? value.join(',') : value)

export const hlParam = (list: readonly PeopleHighlight[]): string => highlightsOf(list).join(',')

export const litHighlights = (search: PeopleSearch): PeopleHighlight[] => highlightsOf(search.hl)

export const hasHighlight = (search: PeopleSearch, hl: PeopleHighlight): boolean =>
  litHighlights(search).includes(hl)

export function toggleHighlight(search: PeopleSearch, hl: PeopleHighlight): PeopleSearch {
  const on = hasHighlight(search, hl)
  const next = highlightsOf(
    on ? litHighlights(search).filter((item) => item !== hl) : [...litHighlights(search), hl],
  )
  const rest: PeopleSearch = { ...search }
  delete rest.hl
  if (!next.includes('groups')) delete rest.groups
  return next.length > 0 ? { ...rest, hl: hlParam(next) } : rest
}

const whoOf = (value: unknown): PeopleWho | undefined => PEOPLE_WHO.find((who) => who === value)

const shapeOf = (value: unknown): PeopleShape | undefined =>
  PEOPLE_SHAPES.find((shape) => shape === value)

const HIGHLIGHT_OF_GROUP: Partial<Record<PeopleGroup, PeopleHighlight>> = {
  leads: 'leads',
  agents: 'agents',
  operations: 'questions',
  coverage: 'gaps',
  needs_fixing: 'fixing',
  access_group: 'groups',
  away: 'away',
}

export function isLegacyPeopleSearch(raw: Record<string, unknown>): boolean {
  const who = whoOf(raw.who)
  return (
    !isView(raw.view) ||
    raw.show !== undefined ||
    raw.layout !== undefined ||
    raw.find !== undefined ||
    searchFlag(raw.agents) ||
    raw.group !== undefined ||
    raw.access_group !== undefined ||
    (raw.who !== undefined && who === undefined) ||
    (who === 'unit' && text(raw.unit) === undefined) ||
    (who !== 'unit' && raw.unit !== undefined) ||
    (raw.hl !== undefined && hlText(raw.hl) !== hlParam(highlightsOf(raw.hl))) ||
    (raw.groups !== undefined && !highlightsOf(raw.hl).includes('groups')) ||
    (raw.view === 'chart' && raw.unit === NOT_IN_DIRECTORY_PARAM)
  )
}

const agentsOff = (value: unknown): boolean =>
  value === false || value === 0 || value === '0' || value === 'false'

export function groupIds(value: string | undefined): string[] | undefined {
  if (value === undefined) return undefined
  if (value === GROUPS_NONE) return []
  return value
    .split(',')
    .map((part) => {
      try {
        return decodeURIComponent(part)
      } catch {
        return part
      }
    })
    .filter((id) => id !== '')
    .slice(0, MAX_COLOURED_GROUPS)
}

export function groupsParam(ids: readonly string[]): string {
  return ids.length === 0
    ? GROUPS_NONE
    : ids
        .slice(0, MAX_COLOURED_GROUPS)
        .map((id) => encodeURIComponent(id))
        .join(',')
}

export function parsePeopleSearch(raw: Record<string, unknown>): PeopleSearch {
  const legacyGroup = groupOf(raw.view)
  const legacyFocus = raw.layout === 'list' && (text(raw.focus) || text(raw.from)) !== undefined
  const legacyList =
    legacyGroup !== undefined ||
    raw.view === 'everyone' ||
    raw.view === 'units' ||
    (raw.layout === 'list' && !legacyFocus)
  const accessGroup = text(raw.access_group)
  const oldGroup = groupOf(raw.group) ?? legacyGroup ?? (accessGroup ? 'access_group' : undefined)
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
  const asked = highlightsOf(raw.hl)
  const fromGroup = oldGroup ? HIGHLIGHT_OF_GROUP[oldGroup] : undefined
  const lit: readonly PeopleHighlight[] = asked.length > 0 ? asked : fromGroup ? [fromGroup] : []
  const hl = lit.length > 0 ? hlParam(lit) : undefined
  const unit = text(raw.unit)
  const shape = shapeOf(raw.shape)
  const askedWho = whoOf(raw.who)
  const who: PeopleWho | undefined =
    askedWho === 'unit' || (askedWho === undefined && unit)
      ? unit
        ? 'unit'
        : undefined
      : (askedWho ?? (oldGroup === 'my_unit' ? 'mine' : undefined))
  const outsideOnChart = view === 'chart' && unit === NOT_IN_DIRECTORY_PARAM
  const scoped = who === 'unit' && !outsideOnChart
  const groups = lit.includes('groups')
    ? (text(raw.groups) ?? (accessGroup ? groupsParam([accessGroup]) : undefined))
    : undefined
  return {
    ...(view && { view }),
    ...(text(raw.q) && { q: text(raw.q) }),
    ...(agentsOff(raw.agents) && { agents: false as const }),
    ...(text(raw.focus) && { focus: text(raw.focus) }),
    ...(text(raw.from) && { from: text(raw.from) }),
    ...(levels !== DEFAULT_LEVELS && { levels }),
    ...(who === 'mine' && { who }),
    ...(scoped && unit && { who: 'unit' as const, unit }),
    ...(hl && { hl }),
    ...(groups && { groups }),
    ...(text(raw.person) && { person: text(raw.person) }),
    ...(text(raw.agent) && { agent: text(raw.agent) }),
    ...(text(raw.unit_panel) && { unit_panel: text(raw.unit_panel) }),
    ...(text(raw.lines) && { lines: text(raw.lines) }),
    ...(shape && { shape }),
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
  if (view === 'chart' && next.unit === NOT_IN_DIRECTORY_PARAM) {
    delete next.unit
    delete next.who
  }
  if (next.who === 'unit' && !next.unit) delete next.who
  if (next.who !== 'unit') delete next.unit
  const lit = litHighlights(search)
  if (lit.length > 0) next.hl = hlParam(lit)
  else delete next.hl
  if (!lit.includes('groups')) delete next.groups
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
    landing ? { ...search, who: DEFAULT_PEOPLE_WHO } : search,
    resolvePeopleView(search, stored, narrow),
  )
}

export const unitListHref = (param: string): string =>
  peopleHref({ who: 'unit', unit: param }, 'list')

export const chartFocusHref = (focus: string, extra: PeopleSearch = {}): string =>
  peopleHref({ ...extra, focus }, 'chart')

export const chartFromHref = (from: string): string => peopleHref({ from }, 'chart')

export const chartGroupHref = (id: string): string =>
  peopleHref({ hl: 'groups', groups: groupsParam([id]) }, 'chart')
