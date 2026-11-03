import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect } from 'react'
import {
  APP_USAGE_WINDOWS,
  DEFAULT_APP_USAGE_WINDOW,
  appUsageApi,
  type AppUsageRow,
} from '../../features/admin-app-usage/api'
import { appUsageSections } from '../../features/admin-app-usage/sections'
import { DetailPage, StateView } from '../../patterns'

type AppUsageSearch = { window?: (typeof APP_USAGE_WINDOWS)[number] }

export const Route = createFileRoute('/admin/app-usage')({
  validateSearch: (raw: Record<string, unknown>): AppUsageSearch => {
    const window = APP_USAGE_WINDOWS.find((choice) => choice === String(raw.window))
    return window && window !== DEFAULT_APP_USAGE_WINDOW ? { window } : {}
  },
  component: AdminAppUsageRoute,
})

function AdminAppUsageRoute() {
  const { window = DEFAULT_APP_USAGE_WINDOW } = Route.useSearch()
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

  return (
    <DetailPage<AppUsageRow[]>
      query={query}
      header={() => ({
        eyebrow: 'Activity center',
        title: 'Apps',
        subtitle:
          'How often each app is opened and by how many people. Counts start once an app is final and cover the apps that the open counts switch includes.',
        menu: [{ label: 'Manage apps', href: '/admin/apps' }],
      })}
      sections={(rows) =>
        appUsageSections(
          rows,
          window,
          (next) =>
            void navigate({
              search: next === DEFAULT_APP_USAGE_WINDOW ? {} : { window: next },
              replace: true,
              resetScroll: false,
            }),
        )
      }
      wide
      loading="Loading app opens…"
      failed={<StateView state="failed" message="Failed to load app opens." />}
      notFound={<StateView state="not_found" message="Data apps are off on this instance." />}
    />
  )
}
