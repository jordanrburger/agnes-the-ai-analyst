import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { ApiError } from '../../api/errors'
import { ViewerPage } from '../../patterns'
import { KindTile } from '../../patterns/KindTile'
import { StateView } from '../../patterns/StateView'
import { StatusMark } from '../../patterns/StatusMark'
import { UrlTabs } from '../../patterns/UrlTabs'
import { canOpenApp } from '../../features/artifacts-filters/appRows'
import { dataAppDetailApi } from '../../features/data-app-detail/api'
import { AGENT_ACCESS_QUERY_KEY, DETAIL_QUERY_KEY } from '../../features/data-app-detail/keys'
import { appState } from '../../features/data-app-detail/present'
import { AppCanvas, LoadFailed, SettingsBlocked } from '../../features/data-app-view/AppCanvas'
import { ROOT_TAB, framePath, tabsOf } from '../../features/data-app-view/model'
import { usePreviewGrant } from '../../features/data-app-view/usePreviewGrant'

interface ViewSearch {
  tab?: string
}

export const Route = createFileRoute('/apps/view/$slug')({
  validateSearch: (raw: Record<string, unknown>): ViewSearch =>
    typeof raw.tab === 'string' && raw.tab ? { tab: raw.tab.slice(0, 128) } : {},
  component: DataAppViewRoute,
})

const NOT_SERVED_STATES = new Set(['stopped', 'failed', 'error'])

function DataAppViewRoute() {
  const { slug } = Route.useParams()
  const { api, bootstrap } = Route.useRouteContext()
  const client = dataAppDetailApi(api)
  const on = bootstrap.switches?.data_app_in_agnes_view === true

  const query = useQuery({
    queryKey: DETAIL_QUERY_KEY(slug),
    queryFn: () => (on ? client.get(slug) : Promise.reject(new ApiError('Not found', 404, []))),
    retry: on ? 1 : false,
  })
  const app = query.data
  const servable =
    app !== undefined &&
    app.kind === 'hosted' &&
    !app.is_draft &&
    !app.trashed_at &&
    canOpenApp(app)
  const running = servable && !NOT_SERVED_STATES.has(app.state ?? '')

  const access = useQuery({
    queryKey: AGENT_ACCESS_QUERY_KEY(slug),
    queryFn: () => client.agentAccess(slug),
    enabled: running,
    retry: false,
  })

  const [attempt, setAttempt] = useState(0)
  const grant = usePreviewGrant(api, slug, running, attempt)

  useEffect(() => {
    if (app) document.title = `${app.name} — ${bootstrap.instance.name}`
  }, [app, bootstrap.instance.name])

  const detailHref = `/apps/detail/${encodeURIComponent(slug)}`
  const notFound = <StateView size="page" state="not_found" message="This app no longer exists." />

  const declared = tabsOf(access.data?.tabs, app?.name ?? 'App')

  return (
    <ViewerPage
      query={query}
      bar={(entity) => {
        const state = appState(entity)
        return {
          back: { href: detailHref, label: 'Back to the app' },
          lead: <KindTile kind="app" size={20} />,
          title: entity.name,
          marks: <StatusMark tone={state.tone} label={state.label} quiet />,
          menu: [
            ...(canOpenApp(entity)
              ? [{ label: 'Open in a new tab', href: entity.url, external: true }]
              : []),
            { label: 'App settings', href: detailHref },
          ],
        }
      }}
      canvas={(entity) => {
        if (!servable) {
          return (
            <SettingsBlocked
              title="This app can't be shown here"
              message={
                entity.is_draft
                  ? 'A draft is opened from its own page once it is deployed.'
                  : 'Only a hosted app that is deployed can be shown inside Agnes.'
              }
              href={detailHref}
            />
          )
        }
        if (!running) {
          return (
            <SettingsBlocked
              title="This app is not running"
              message="A stopped or failed app does not start when it is opened. Its owner or an admin starts it again by deploying it from the app's page."
              href={detailHref}
            />
          )
        }
        const open = (path: string, title: string) => (
          <AppCanvas
            grant={grant}
            src={framePath(slug, path)}
            title={title}
            openHref={entity.url}
            onRetry={() => setAttempt((n) => n + 1)}
          />
        )
        if (declared.length === 0) return open('', entity.name)
        return (
          <UrlTabs
            label={`${entity.name} tabs`}
            source={{ param: 'tab' }}
            defaultTab={ROOT_TAB}
            tabs={declared.map((tab) => ({
              id: tab.id,
              title: tab.label,
              content: open(tab.path, `${entity.name} — ${tab.label}`),
            }))}
          />
        )
      }}
      panel={null}
      onPanelChange={() => undefined}
      loading="Loading app…"
      failed={<LoadFailed onRetry={() => void query.refetch()} />}
      notFound={notFound}
    />
  )
}
