import { useQuery } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import { StateView, type ListPanePageProps } from '../../patterns'
import { useUrlSearchTerm } from '../../patterns/listState'
import { SPLIT_QUERY, useNarrow } from '../../patterns/useNarrow'
import type { ApiClient } from '../../api/client'
import { peopleApi, unitsKey } from './api'
import { findUnit, flattenUnits, unitParam } from './model'
import { UnitDetail } from './UnitDetail'
import { UnitTreePane } from './UnitTreePane'
import { PeopleTabs } from './PeopleTabs'
import { OutsideDirectory } from './OutsideDirectory'
import { NOT_IN_DIRECTORY_PARAM, peopleHref, type PeopleSearch } from './peopleView'

export function usePeopleUnitsPage({
  api,
  search,
  enabled,
}: {
  api: ApiClient
  search: PeopleSearch
  enabled: boolean
}): ListPanePageProps {
  const navigate = useNavigate()
  const narrow = useNarrow(SPLIT_QUERY)
  const tree = useQuery({ queryKey: unitsKey, queryFn: peopleApi.units, enabled })
  const { term, setTerm } = useUrlSearchTerm('find', enabled)
  const units = tree.data?.units
  const picked = search.unit ?? (!narrow && units?.[0] ? unitParam(units[0].unit_path) : undefined)
  const node = picked && units ? findUnit(units, picked) : undefined
  const go = (next: PeopleSearch, push: boolean) =>
    void navigate({
      href: peopleHref({ ...search, ...next }, 'units'),
      replace: !push,
      resetScroll: false,
    })
  const backHref = narrow ? peopleHref({ ...search, unit: undefined }, 'units') : undefined
  return {
    header: {
      title: 'People',
      count: units ? flattenUnits(units).length : undefined,
      subtitle:
        'The company as the directory knows it. A unit of people comes from the imported directory and names no lead. An agent-led unit is led by an agent, with the person who answers for it, and holds only agents.',
    },
    tabs: <PeopleTabs active="units" search={search} />,
    list: (
      <UnitTreePane
        units={units}
        pending={tree.isPending}
        failed={tree.isError}
        error={tree.error}
        onRetry={() => void tree.refetch()}
        selected={picked}
        term={term}
        onTerm={setTerm}
        onOpen={(param) => go({ unit: param }, true)}
        phone={narrow}
      />
    ),
    pane:
      picked === NOT_IN_DIRECTORY_PARAM ? (
        <OutsideDirectory backHref={backHref} />
      ) : picked && units && units.length > 0 ? (
        <UnitDetail api={api} param={picked} node={node} backHref={backHref} />
      ) : null,
    empty: (
      <StateView
        state={tree.isPending ? 'loading' : 'empty'}
        size="page"
        title={tree.isPending ? undefined : 'Pick a unit'}
        message={
          tree.isPending ? 'Loading units' : 'Pick a unit to see who sits in it and its agents.'
        }
      />
    ),
    paneKey: picked,
    recordOpen: search.unit !== undefined,
  }
}
