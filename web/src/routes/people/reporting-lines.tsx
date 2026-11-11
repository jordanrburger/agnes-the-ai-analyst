import { createFileRoute, defaultStringifySearch } from '@tanstack/react-router'
import { IndexPage, ViewTabs } from '../../patterns'
import { PeopleTabs, REPORTING_LINES_PATH } from '../../features/people/PeopleTabs'
import { ReportingTree } from '../../features/people/ReportingTree'

type ReportingLinesSearch = { from?: string; show?: 'agents' }

function validateSearch(raw: Record<string, unknown>): ReportingLinesSearch {
  const from = typeof raw.from === 'string' && raw.from.trim() !== '' ? raw.from : undefined
  return {
    ...(from && { from }),
    ...(raw.show === 'agents' && { show: 'agents' as const }),
  }
}

export const Route = createFileRoute('/people/reporting-lines')({
  validateSearch,
  component: ReportingLinesRoute,
})

function showHref(search: ReportingLinesSearch, show: 'people' | 'agents'): string {
  return (
    REPORTING_LINES_PATH +
    defaultStringifySearch({ ...search, show: show === 'agents' ? 'agents' : undefined })
  )
}

function ReportingLinesRoute() {
  const search = Route.useSearch()
  const navigate = Route.useNavigate()
  const set = (next: Partial<ReportingLinesSearch>) =>
    void navigate({
      search: (prev) => ({ ...prev, ...next }),
      replace: true,
      resetScroll: false,
    })
  return (
    <IndexPage
      header={{
        title: 'Reporting lines',
        subtitle:
          'Who reports to whom, from one person down. An agent sits under the person who answers for it and may lead agents and a unit of its own; nobody reports to an agent.',
      }}
      secondaryAction={{ label: 'Show as list', href: '/people/units' }}
      tabs={<PeopleTabs active="reporting-lines" />}
      views={
        <ViewTabs
          views={[
            { id: 'people', label: 'People', href: showHref(search, 'people') },
            { id: 'agents', label: 'People and agents', href: showHref(search, 'agents') },
          ]}
          activeId={search.show ?? 'people'}
          onSelect={(id) => set({ show: id === 'agents' ? 'agents' : undefined })}
        />
      }
      sections={
        <ReportingTree
          show={search.show ?? 'people'}
          from={search.from}
          onFrom={(from) => set({ from })}
        />
      }
    />
  )
}
