import { createFileRoute, redirect } from '@tanstack/react-router'
import { stringifySearch } from '../../searchParams'
import { IndexPage, ViewTabs } from '../../patterns'
import {
  PEOPLE_LIST_PATH,
  PeopleTabs,
  REPORTING_LINES_PATH,
} from '../../features/people/PeopleTabs'
import { ReportingTree } from '../../features/people/ReportingTree'
import { personHref } from '../../features/people/model'
import { DEFAULT_LEVELS, clampLevels } from '../../features/people/chartLevels'

type ReportingLinesSearch = {
  from?: string
  focus?: string
  show?: 'agents'
  layout?: 'chart' | 'focus'
  levels?: number
}

function levelsOf(raw: unknown): number {
  return clampLevels(typeof raw === 'number' ? raw : Number(raw ?? DEFAULT_LEVELS))
}

function validateSearch(raw: Record<string, unknown>): ReportingLinesSearch {
  const from = typeof raw.from === 'string' && raw.from.trim() !== '' ? raw.from : undefined
  const focus = typeof raw.focus === 'string' && raw.focus.trim() !== '' ? raw.focus : undefined
  return {
    ...(from && { from }),
    ...(focus && { focus }),
    ...(raw.show === 'agents' && { show: 'agents' as const }),
    ...((raw.layout === 'chart' || raw.layout === 'focus' || raw.layout === 'list') && {
      layout: raw.layout === 'list' ? ('focus' as const) : raw.layout,
    }),
    ...(levelsOf(raw.levels) !== DEFAULT_LEVELS && { levels: levelsOf(raw.levels) }),
  }
}

const LIST_KEYS = ['q', 'view', 'unit', 'agents'] as const

export const Route = createFileRoute('/people/')({
  validateSearch,
  beforeLoad: ({ location }) => {
    const raw = location.search as Record<string, unknown>
    if (!LIST_KEYS.some((key) => raw[key] !== undefined)) return
    throw redirect({
      href:
        PEOPLE_LIST_PATH +
        stringifySearch(
          Object.fromEntries(
            LIST_KEYS.filter((key) => raw[key] !== undefined).map((key) => [key, raw[key]]),
          ),
        ),
      replace: true,
    })
  },
  component: PeopleRoute,
})

function showHref(search: ReportingLinesSearch, show: 'people' | 'agents'): string {
  return (
    REPORTING_LINES_PATH +
    stringifySearch({ ...search, show: show === 'agents' ? 'agents' : undefined })
  )
}

function PeopleRoute() {
  const { bootstrap } = Route.useRouteContext()
  const search = Route.useSearch()
  const navigate = Route.useNavigate()
  const set = (next: Partial<ReportingLinesSearch>, push = false) =>
    void navigate({
      search: (prev) => ({ ...prev, ...next }),
      replace: !push,
      resetScroll: false,
    })
  return (
    <IndexPage
      header={{
        title: 'People',
        subtitle:
          'Who reports to whom, from one person down. An agent sits under the person who answers for it and may lead agents and a unit of its own; nobody reports to an agent.',
      }}
      secondaryAction={
        bootstrap.user.email
          ? { label: 'My card', href: personHref(bootstrap.user.email) }
          : undefined
      }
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
          layout={search.layout}
          levels={search.levels ?? DEFAULT_LEVELS}
          from={search.from}
          focus={search.focus}
          viewer={bootstrap.user.email ?? undefined}
          isAdmin={Boolean(bootstrap.user.is_admin)}
          onShow={(show) => set({ show: show === 'agents' ? 'agents' : undefined })}
          onLayout={(layout) => set({ layout }, true)}
          onLevels={(levels) => set({ levels: levels === DEFAULT_LEVELS ? undefined : levels })}
          onFrom={(from) => set({ from })}
          onFocus={(focus) => set({ focus })}
          onFind={(focus) => set({ from: undefined, focus }, true)}
        />
      }
    />
  )
}
