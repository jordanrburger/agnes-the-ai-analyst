import { useQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { ListPanePage, StateView } from '../../patterns'
import { SPLIT_QUERY, useNarrow } from '../../patterns/useNarrow'
import { peopleApi, unitsKey } from '../../features/people/api'
import { findUnit, flattenUnits, unitParam } from '../../features/people/model'
import { UnitDetail, type UnitDisplay } from '../../features/people/UnitDetail'
import { UnitTreePane } from '../../features/people/UnitTreePane'
import { PeopleTabs } from '../../features/people/PeopleTabs'
import { OutsideDirectory } from '../../features/people/OutsideDirectory'
import { NOT_IN_DIRECTORY_PARAM } from '../../features/people/UnitTreePane'

type UnitsSearch = { unit?: string; q?: string; display?: 'tree' }

function validateSearch(raw: Record<string, unknown>): UnitsSearch {
  const text = (value: unknown) =>
    typeof value === 'string' && value.trim() !== '' ? value : undefined
  return {
    unit: text(raw.unit),
    q: text(raw.q),
    ...(raw.display === 'tree' && { display: 'tree' as const }),
  }
}

export const Route = createFileRoute('/people/units')({
  validateSearch,
  component: UnitsRoute,
})

const HREF = '/people/units'

function UnitsRoute() {
  const { api } = Route.useRouteContext()
  const search = Route.useSearch()
  const navigate = Route.useNavigate()
  const narrow = useNarrow(SPLIT_QUERY)
  const tree = useQuery({ queryKey: unitsKey, queryFn: peopleApi.units })
  const units = tree.data?.units
  const picked = search.unit ?? (!narrow && units?.[0] ? unitParam(units[0].unit_path) : undefined)
  const node = picked && units ? findUnit(units, picked) : undefined
  const display: UnitDisplay = search.display ?? 'list'
  const open = (unit: string | undefined, push = true) =>
    void navigate({
      search: (prev) => ({ ...prev, unit }),
      replace: !push,
      resetScroll: false,
    })
  const term = search.q ?? ''
  const backHref = narrow ? (term ? `${HREF}?q=${encodeURIComponent(term)}` : HREF) : undefined
  return (
    <ListPanePage
      header={{
        title: 'Units',
        count: units ? flattenUnits(units).length : undefined,
        subtitle:
          'The company as the directory knows it. A unit of people comes from the imported directory and names no lead. An agent-led unit is led by an agent, with the person who answers for it, and holds only agents.',
      }}
      tabs={<PeopleTabs active="units" />}
      list={
        <UnitTreePane
          units={units}
          pending={tree.isPending}
          failed={tree.isError}
          error={tree.error}
          onRetry={() => void tree.refetch()}
          selected={picked}
          term={term}
          onTerm={(next) =>
            void navigate({
              search: (prev) => ({ ...prev, q: next || undefined }),
              replace: true,
              resetScroll: false,
            })
          }
          onOpen={(param) => open(param)}
          phone={narrow}
        />
      }
      pane={
        picked === NOT_IN_DIRECTORY_PARAM ? (
          <OutsideDirectory backHref={backHref} />
        ) : picked && units && units.length > 0 ? (
          <UnitDetail
            api={api}
            param={picked}
            node={node}
            display={display}
            onDisplay={(next) =>
              void navigate({
                search: (prev) => ({ ...prev, display: next === 'tree' ? 'tree' : undefined }),
                replace: true,
                resetScroll: false,
              })
            }
            backHref={backHref}
          />
        ) : null
      }
      empty={
        <StateView
          state={tree.isPending ? 'loading' : 'empty'}
          size="page"
          title={tree.isPending ? undefined : 'Pick a unit'}
          message={
            tree.isPending ? 'Loading units' : 'Pick a unit to see who sits in it and its agents.'
          }
        />
      }
      paneKey={picked}
      recordOpen={search.unit !== undefined}
    />
  )
}
