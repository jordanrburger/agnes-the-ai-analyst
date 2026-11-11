import { Button } from '@keboola/design'
import { defaultStringifySearch } from '@tanstack/react-router'
import { AppLink, Note, type Facet, type FacetSelection, type StateMessage } from '../../patterns'
import {
  flattenUnits,
  unitParam,
  type PeopleSearchResponse,
  type PeopleSearchRow,
  type PeopleView,
  type PeopleViewCounts,
  type UnitNode,
} from './model'

export interface PeopleSearch {
  q?: string
  view?: Exclude<PeopleView, 'everyone'>
  unit?: string
  agents?: true
}

export const PEOPLE_PATH = '/people/list'

export const PEOPLE_SUBTITLE =
  'Who is who, who reports to whom and what each person answers for. Someone the directory does not know yet reads “Not in the directory”.'

export const ACCOUNTS_ONLY =
  'The Directory has not been imported yet, so only Agnes accounts are listed.'

export const SHOW_AGENTS = 'Show agents'

export const PEOPLE_VIEWS: readonly { id: PeopleView; label: string }[] = [
  { id: 'everyone', label: 'Everyone' },
  { id: 'my_unit', label: 'My unit' },
  { id: 'leads', label: 'Leads' },
  { id: 'agents', label: 'Agents' },
]

export function peopleViewHref(search: PeopleSearch, view: PeopleView): string {
  return (
    PEOPLE_PATH +
    defaultStringifySearch({ ...search, view: view === 'everyone' ? undefined : view })
  )
}

export function viewCount(
  counts: PeopleViewCounts | null | undefined,
  view: PeopleView,
): number | undefined {
  const value = counts?.[view]
  return typeof value === 'number' ? value : undefined
}

export function peopleFacets(
  units: readonly UnitNode[],
  search: PeopleSearch,
): { list: Facet<PeopleSearchRow>[]; selection: FacetSelection } {
  const unitSelection = search.unit ? [search.unit] : []
  const agentSelection = search.agents ? [SHOW_AGENTS] : []
  const options = flattenUnits(units).map((unit) => unitParam(unit.unit_path))
  return {
    list: [
      {
        key: 'unit',
        label: 'Unit',
        values: () => unitSelection,
        options: options.length > 0 ? options : unitSelection,
        single: true,
      },
      ...(search.view === 'agents' || search.view === 'leads'
        ? []
        : [
            {
              key: 'agents',
              label: SHOW_AGENTS,
              values: () => agentSelection,
              options: [SHOW_AGENTS],
              toggle: true,
            } satisfies Facet<PeopleSearchRow>,
          ]),
    ],
    selection: {
      ...(unitSelection.length > 0 && { unit: unitSelection }),
      ...(agentSelection.length > 0 && { agents: agentSelection }),
    },
  }
}

export function emptyMessage({
  directoryEmpty,
  unavailable,
}: {
  directoryEmpty: boolean
  unavailable: PeopleSearchResponse['view_unavailable']
}): StateMessage {
  if (directoryEmpty)
    return {
      title: 'Nobody is in the directory yet',
      message: 'An admin imports an HR export.',
    }
  if (unavailable === 'not_in_directory')
    return {
      title: 'No unit to show',
      message: 'You are not in the directory yet, so there is no unit to show.',
    }
  return {
    title: 'Nobody is listed here',
    message: 'People appear here once the directory places them in this view.',
  }
}

export function emptyAdminAction() {
  return (
    <Button asChild variant="primary">
      <AppLink href="/admin/directory">Open Admin → Directory</AppLink>
    </Button>
  )
}

export function AccountsOnlyNote() {
  return (
    <Note tone="neutral" action={{ label: 'Open Admin → Directory', href: '/admin/directory' }}>
      {ACCOUNTS_ONLY}
    </Note>
  )
}
