import { Button } from '@keboola/design'
import { AppLink, Note, type Facet, type FacetSelection, type StateMessage } from '../../patterns'
import {
  flattenUnits,
  unitParam,
  type PeopleSearchResponse,
  type PeopleSearchRow,
  type PeopleView,
  type UnitNode,
} from './model'

export interface PeopleSearch {
  q?: string
  view?: Exclude<PeopleView, 'everyone'>
  unit?: string
  agents?: true
}

export const PEOPLE_PATH = '/people'

export const PEOPLE_SUBTITLE =
  'Who is who, who reports to whom and what each person answers for. Someone the directory does not know yet reads “Not in the directory”.'

export const ACCOUNTS_ONLY =
  'The Directory has not been imported yet, so only Agnes accounts are listed.'

export const SHOW_AGENTS = 'Show agents'

export const SHOW_LABEL = 'Show'

const VIEW_LABELS: Record<Exclude<PeopleView, 'everyone'>, string> = {
  my_unit: 'My unit',
  leads: 'Leads',
}

export function viewFromLabel(label: string | undefined): PeopleSearch['view'] {
  if (label === VIEW_LABELS.my_unit) return 'my_unit'
  if (label === VIEW_LABELS.leads) return 'leads'
  return undefined
}

export function peopleFacets(
  units: readonly UnitNode[],
  search: PeopleSearch,
): { list: Facet<PeopleSearchRow>[]; selection: FacetSelection } {
  const viewSelection = search.view ? [VIEW_LABELS[search.view]] : []
  const unitSelection = search.unit ? [search.unit] : []
  const agentSelection = search.agents ? [SHOW_AGENTS] : []
  const options = flattenUnits(units).map((unit) => unitParam(unit.unit_path))
  return {
    list: [
      {
        key: 'view',
        label: SHOW_LABEL,
        values: () => viewSelection,
        options: [VIEW_LABELS.my_unit, VIEW_LABELS.leads],
        single: true,
      },
      {
        key: 'unit',
        label: 'Unit',
        values: () => unitSelection,
        options: options.length > 0 ? options : unitSelection,
        single: true,
      },
      {
        key: 'agents',
        label: SHOW_AGENTS,
        values: () => agentSelection,
        options: [SHOW_AGENTS],
        toggle: true,
      },
    ],
    selection: {
      ...(viewSelection.length > 0 && { view: viewSelection }),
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
