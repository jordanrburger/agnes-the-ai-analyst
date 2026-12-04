import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo } from 'react'
import {
  APP_USAGE_WINDOWS,
  DEFAULT_APP_USAGE_WINDOW,
  appUsageApi,
  type AppUsageRow,
} from '../../features/admin-app-usage/api'
import {
  APP_USAGE_COLUMNS,
  AppUsageIntro,
  DEFAULT_ORDERING,
  ORDERINGS,
  appUsageFacets,
  measuredApps,
  sortApps,
} from '../../features/admin-app-usage/sections'
import { DisplayMenu, IndexPage, type FacetSelection } from '../../patterns'
import { useValidatedSearch } from '../../useValidatedSearch'

type AppUsageSearch = {
  window?: (typeof APP_USAGE_WINDOWS)[number]
  q?: string
  owner?: string
  opened?: string
  sort?: string
}

function validateSearch(raw: Record<string, unknown>): AppUsageSearch {
  const out: AppUsageSearch = {}
  const window = APP_USAGE_WINDOWS.find((choice) => choice === String(raw.window))
  if (window && window !== DEFAULT_APP_USAGE_WINDOW) out.window = window
  for (const key of ['q', 'owner', 'opened'] as const)
    if (typeof raw[key] === 'string' && raw[key]) out[key] = raw[key]
  if (
    typeof raw.sort === 'string' &&
    raw.sort !== DEFAULT_ORDERING &&
    ORDERINGS.some((o) => o.value === raw.sort)
  )
    out.sort = raw.sort
  return out
}

export const Route = createFileRoute('/admin/app-usage')({
  validateSearch,
  component: AdminAppUsageRoute,
})

function AdminAppUsageRoute() {
  const routed = useValidatedSearch(Route)
  const search = useMemo(() => validateSearch(routed), [routed])
  const window = search.window ?? DEFAULT_APP_USAGE_WINDOW
  const sort = search.sort ?? DEFAULT_ORDERING
  const navigate = Route.useNavigate()
  const { api, bootstrap } = Route.useRouteContext()
  const query = useQuery({
    queryKey: ['admin-app-usage', window],
    queryFn: () => appUsageApi(api).usage(window),
    placeholderData: keepPreviousData,
    retry: false,
  })

  useEffect(() => {
    document.title = `Apps — ${bootstrap.instance.name}`
  }, [bootstrap.instance.name])

  const update = (patch: Partial<AppUsageSearch>) =>
    void navigate({
      resetScroll: false,
      replace: true,
      search: (prev: AppUsageSearch) => {
        const next: AppUsageSearch = { ...prev, ...patch }
        if (next.window === DEFAULT_APP_USAGE_WINDOW) delete next.window
        if (next.sort === DEFAULT_ORDERING) delete next.sort
        for (const key of ['q', 'owner', 'opened'] as const) if (!next[key]) delete next[key]
        return next
      },
    })

  const apps = useMemo(
    () => (query.data ? sortApps(measuredApps(query.data), sort) : undefined),
    [query.data, sort],
  )
  const selection: FacetSelection = {
    ...(search.owner ? { owner: search.owner.split('\n') } : {}),
    ...(search.opened ? { opened: [search.opened] } : {}),
  }

  return (
    <IndexPage<AppUsageRow>
      header={{
        title: 'Apps',
        subtitle:
          'How often each app is opened and by how many people. Counts start once an app is final and cover the apps that the open counts switch includes.',
        menu: [{ label: 'Manage apps', href: '/admin/apps' }],
      }}
      intro={
        query.data ? (
          <AppUsageIntro
            rows={query.data}
            window={window}
            onWindowChange={(next) => update({ window: next })}
          />
        ) : undefined
      }
      search={{
        label: 'Search apps',
        placeholder: 'Search name, slug or owner',
        value: search.q ?? '',
        onChange: (q) => update({ q }),
        searchText: (row) => [row.name, row.slug, row.owner_email],
      }}
      facets={{
        label: 'Filter apps',
        noun: 'app',
        list: appUsageFacets(query.data ?? []),
        selection,
        onChange: (next) =>
          update({
            owner: next.owner?.join('\n') || undefined,
            opened: next.opened?.at(-1) || undefined,
          }),
      }}
      display={
        <DisplayMenu
          ordering={{ items: ORDERINGS, value: sort, onChange: (next) => update({ sort: next }) }}
          changed={sort !== DEFAULT_ORDERING}
          onReset={() => update({ sort: DEFAULT_ORDERING })}
        />
      }
      query={{
        data: apps,
        isPending: query.isPending,
        isError: query.isError,
        error: query.error,
      }}
      body={{
        columns: APP_USAGE_COLUMNS,
        rowKey: (row) => row.slug,
        messages: {
          loading: 'Loading app opens…',
          empty: 'No app opens are counted on this instance.',
          failed: query.error ? `Failed to load: ${query.error.message}` : undefined,
        },
      }}
    />
  )
}
