import { useQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { ListPanePage, StateView } from '../../patterns'
import { SPLIT_QUERY, useNarrow } from '../../patterns/useNarrow'
import { peopleApi, unitsKey } from '../../features/people/api'
import { PeopleTabs, REPORTING_LINES_PATH } from '../../features/people/PeopleTabs'
import { PersonDetail } from '../../features/people/PersonDetail'
import {
  ReportingLinesPane,
  type ReportingLinesShow,
} from '../../features/people/ReportingLinesPane'

type ReportingLinesSearch = { person?: string; show?: 'agents' }

function validateSearch(raw: Record<string, unknown>): ReportingLinesSearch {
  const person = typeof raw.person === 'string' && raw.person.trim() !== '' ? raw.person : undefined
  return {
    ...(person && { person }),
    ...(raw.show === 'agents' && { show: 'agents' as const }),
  }
}

export const Route = createFileRoute('/people/reporting-lines')({
  validateSearch,
  component: ReportingLinesRoute,
})

function personLink(email: string, show: ReportingLinesShow): string {
  const params = new URLSearchParams({ person: email })
  if (show === 'agents') params.set('show', 'agents')
  return `${REPORTING_LINES_PATH}?${params.toString()}`
}

function ReportingLinesRoute() {
  const { bootstrap } = Route.useRouteContext()
  const search = Route.useSearch()
  const navigate = Route.useNavigate()
  const narrow = useNarrow(SPLIT_QUERY)
  const units = useQuery({ queryKey: unitsKey, queryFn: peopleApi.units })
  const show: ReportingLinesShow = search.show ?? 'people'
  const me = bootstrap.user.email ?? undefined
  const picked = search.person ?? (narrow ? undefined : me)
  return (
    <ListPanePage
      header={{
        title: 'Reporting lines',
        subtitle:
          'Who reports to whom, from one person down. An agent sits under the person who answers for it and may lead agents and a unit of its own; nobody reports to an agent.',
      }}
      tabs={<PeopleTabs active="reporting-lines" />}
      list={
        <ReportingLinesPane
          show={show}
          onShow={(next) =>
            void navigate({
              search: (prev) => ({ ...prev, show: next === 'agents' ? 'agents' : undefined }),
              replace: true,
              resetScroll: false,
            })
          }
          units={units.data?.units ?? []}
          phone={narrow}
          opener={{
            selected: picked,
            href: (email) => personLink(email, show),
            onPerson: (email) =>
              void navigate({
                search: (prev) => ({ ...prev, person: email }),
                resetScroll: false,
              }),
          }}
        />
      }
      pane={
        picked ? (
          <PersonDetail
            id={picked}
            back={
              narrow
                ? {
                    href:
                      show === 'agents'
                        ? `${REPORTING_LINES_PATH}?show=agents`
                        : REPORTING_LINES_PATH,
                    label: 'Reporting lines',
                  }
                : null
            }
          />
        ) : null
      }
      empty={
        <StateView
          state="empty"
          size="page"
          title="Pick a person"
          message="Pick a person to see their card beside the reporting lines."
        />
      }
      paneKey={picked}
      recordOpen={search.person !== undefined}
    />
  )
}
