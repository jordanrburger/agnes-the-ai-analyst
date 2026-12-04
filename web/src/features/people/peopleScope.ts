import type { PeopleView } from './model'
import {
  TOP_FOCUS,
  agentsShown,
  litHighlights,
  peopleHref,
  type PeopleGroup,
  type PeopleHighlight,
  type PeopleSearch,
  type PeopleViewId,
} from './peopleView'

export interface MineUnit {
  path: string | undefined
  pending: boolean
  none?: boolean
}

export const effectiveHighlights = (
  search: PeopleSearch,
  isAdmin: boolean,
): readonly PeopleHighlight[] => litHighlights(search).filter((hl) => hl !== 'fixing' || isAdmin)

export const isLit = (search: PeopleSearch, isAdmin: boolean, hl: PeopleHighlight): boolean =>
  effectiveHighlights(search, isAdmin).includes(hl)

export const forcesAgents = (search: PeopleSearch): boolean =>
  litHighlights(search).some((hl) => hl === 'agents' || hl === 'gaps')

export const includeAgents = (search: PeopleSearch): boolean =>
  agentsShown(search) || forcesAgents(search)

const teamByDefault = (search: PeopleSearch, isAdmin: boolean): boolean =>
  !search.from && search.who !== 'unit' && effectiveHighlights(search, isAdmin).length === 0

export const teamShaped = (search: PeopleSearch, isAdmin: boolean): boolean =>
  search.shape === 'team' || (search.shape !== 'tree' && teamByDefault(search, isAdmin))

export const leavingTeam = (search: PeopleSearch): Pick<PeopleSearch, 'shape'> =>
  search.shape === 'team' ? { shape: undefined } : {}

export const PEOPLE_TAB_IDS = ['team', 'tree', 'list'] as const
export type PeopleTabId = (typeof PEOPLE_TAB_IDS)[number]

export const PEOPLE_TAB_LABELS: Record<PeopleTabId, string> = {
  team: 'Team',
  tree: 'Whole tree',
  list: 'List',
}

export const PEOPLE_TAB_VIEW: Record<PeopleTabId, PeopleViewId> = {
  team: 'chart',
  tree: 'chart',
  list: 'list',
}

export const peopleTabOf = (
  search: PeopleSearch,
  view: PeopleViewId,
  isAdmin: boolean,
): PeopleTabId => (view === 'list' ? 'list' : teamShaped(search, isAdmin) ? 'team' : 'tree')

export function peopleTabHref(
  search: PeopleSearch,
  tab: PeopleTabId,
  isAdmin: boolean,
  noUnitOfMine: boolean,
): string {
  const focus = search.focus === TOP_FOCUS ? undefined : search.focus
  if (tab === 'list') return peopleHref({ ...search, focus, shape: undefined }, 'list')
  if (tab === 'tree')
    return peopleHref(
      {
        ...search,
        focus: search.from ? undefined : focus,
        shape: 'tree',
        ...(noUnitOfMine && { who: undefined }),
      },
      'chart',
    )
  return peopleHref(
    { ...search, shape: teamByDefault(search, isAdmin) ? undefined : 'team' },
    'chart',
  )
}

export const HIGHLIGHT_LABELS: Record<PeopleHighlight, string> = {
  leads: 'Leads',
  agents: 'Agents',
  groups: 'Groups',
  questions: 'Agent questions',
  gaps: 'Coverage gaps',
  away: 'Away',
  fixing: 'Needs fixing',
}

export const CHART_LENS: Partial<Record<PeopleHighlight, PeopleGroup>> = {
  leads: 'leads',
  agents: 'agents',
  questions: 'operations',
  gaps: 'coverage',
  away: 'away',
  fixing: 'needs_fixing',
}

export const HIGHLIGHT_OF_LENS: Partial<Record<string, PeopleHighlight>> = {
  leads: 'leads',
  agents: 'agents',
  operations: 'questions',
  coverage: 'gaps',
  away: 'away',
  needs_fixing: 'fixing',
  access_group: 'groups',
}

export interface ChartScope {
  groups: readonly PeopleGroup[]
  accessGroups?: readonly string[]
  unit?: string
  waiting?: boolean
}

export function chartScope(
  search: PeopleSearch,
  { isAdmin, mine, coloured }: { isAdmin: boolean; mine: MineUnit; coloured: readonly string[] },
): ChartScope {
  const groups = effectiveHighlights(search, isAdmin).flatMap((hl): PeopleGroup[] => {
    if (hl === 'groups') return coloured.length > 0 ? ['access_group'] : []
    const lens = CHART_LENS[hl]
    return lens ? [lens] : []
  })
  const accessGroups = groups.includes('access_group') ? coloured : undefined
  const lit = { groups, ...(accessGroups && { accessGroups }) }
  if (search.who === 'unit') return { ...lit, unit: search.unit }
  if (search.who !== 'mine') return lit
  if (groups.length === 0) return { groups: ['my_unit'] }
  if (mine.path) return { ...lit, unit: mine.path }
  return mine.pending ? { groups: [], waiting: true } : { groups: ['my_unit'] }
}

const LIST_VIEW: Partial<Record<PeopleHighlight, PeopleView>> = {
  leads: 'leads',
  agents: 'agents',
  questions: 'operations',
  gaps: 'coverage',
  away: 'away',
}

export type ClientSource = 'groups' | 'fixing'

export interface ListScope {
  views: readonly PeopleView[]
  clients: readonly ClientSource[]
  unit?: string
  waiting?: boolean
  unavailable?: boolean
}

export function listScope(
  search: PeopleSearch,
  { isAdmin, mine }: { isAdmin: boolean; mine: MineUnit },
): ListScope {
  const lit = effectiveHighlights(search, isAdmin)
  const clients = lit.filter((hl): hl is ClientSource => hl === 'groups' || hl === 'fixing')
  const views = lit.flatMap((hl): PeopleView[] => {
    const view = LIST_VIEW[hl]
    return view ? [view] : []
  })
  if (search.who === 'unit') return { views, clients, unit: search.unit }
  if (search.who !== 'mine') return { views, clients }
  if (lit.length === 0) return { views: ['my_unit'], clients: [] }
  if (mine.path) return { views, clients, unit: mine.path }
  if (mine.pending) return { views: [], clients: [], waiting: true }
  return clients.length > 0
    ? { views, clients, unavailable: true }
    : { views: ['my_unit'], clients: [] }
}
