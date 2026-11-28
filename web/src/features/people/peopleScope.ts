import type { PeopleView } from './model'
import {
  agentsShown,
  type PeopleGroup,
  type PeopleHighlight,
  type PeopleSearch,
} from './peopleView'

export interface MineUnit {
  path: string | undefined
  pending: boolean
}

export const effectiveHighlight = (
  search: PeopleSearch,
  isAdmin: boolean,
): PeopleHighlight | undefined => (search.hl === 'fixing' && !isAdmin ? undefined : search.hl)

export const includeAgents = (search: PeopleSearch): boolean =>
  agentsShown(search) || search.hl === 'agents' || search.hl === 'gaps'

const CHART_LENS: Partial<Record<PeopleHighlight, PeopleGroup>> = {
  leads: 'leads',
  agents: 'agents',
  questions: 'operations',
  gaps: 'coverage',
  away: 'away',
  fixing: 'needs_fixing',
}

export interface ChartScope {
  group?: PeopleGroup
  accessGroups?: readonly string[]
  unit?: string
  waiting?: boolean
}

export function chartScope(
  search: PeopleSearch,
  { isAdmin, mine, coloured }: { isAdmin: boolean; mine: MineUnit; coloured: readonly string[] },
): ChartScope {
  const hl = effectiveHighlight(search, isAdmin)
  const group: PeopleGroup | undefined =
    hl === 'groups'
      ? coloured.length > 0
        ? 'access_group'
        : undefined
      : hl
        ? CHART_LENS[hl]
        : undefined
  const accessGroups = group === 'access_group' ? coloured : undefined
  if (search.who === 'unit') return { group, accessGroups, unit: search.unit }
  if (search.who !== 'mine') return { group, accessGroups }
  if (!group) return { group: 'my_unit' }
  if (mine.path) return { group, accessGroups, unit: mine.path }
  return mine.pending ? { waiting: true } : { group: 'my_unit' }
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
  view?: PeopleView
  unit?: string
  client?: ClientSource
  waiting?: boolean
  unavailable?: boolean
}

export function listScope(
  search: PeopleSearch,
  { isAdmin, mine }: { isAdmin: boolean; mine: MineUnit },
): ListScope {
  const hl = effectiveHighlight(search, isAdmin)
  const client: ClientSource | undefined = hl === 'groups' || hl === 'fixing' ? hl : undefined
  const view = hl ? LIST_VIEW[hl] : undefined
  if (search.who === 'unit') return { view, unit: search.unit, client }
  if (search.who !== 'mine') return { view, client }
  if (!hl) return { view: 'my_unit' }
  if (mine.path) return { view, unit: mine.path, client }
  if (mine.pending) return { waiting: true }
  return client ? { client, unavailable: true } : { view: 'my_unit' }
}
