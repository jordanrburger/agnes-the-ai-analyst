import { useQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useMemo } from 'react'
import { dataAppsApi } from '../../features/data-apps-index/api'
import { dataAppColumns } from '../../features/data-apps-index/columns'
import { IndexPage } from '../../patterns'

const SUBTITLE =
  'Hosted web apps deployed from a git repo, plus linked apps running elsewhere (e.g. Keboola). ' +
  "Owners and Admin can deploy, stop, and view logs for hosted apps from an app's detail page."

const DISABLED_MESSAGE = (
  <>
    <p>Data apps aren&apos;t enabled on this instance.</p>
    <p>
      An admin can turn the feature on by adding a <code>data_apps:</code> block with{' '}
      <code>enabled: true</code> to <code>config/instance.yaml</code>.
    </p>
  </>
)

const NO_APPS_MESSAGE = (
  <>
    <p>No data apps yet.</p>
    <p>
      Apps are created via <code>POST /api/data-apps</code> — see the API reference for the full
      create/deploy flow.
    </p>
  </>
)

export const Route = createFileRoute('/apps/')({
  component: DataAppsIndexRoute,
})

function DataAppsIndexRoute() {
  const { api } = Route.useRouteContext()
  const client = useMemo(() => dataAppsApi(api), [api])
  const page = useQuery({ queryKey: ['data-apps'], queryFn: client.list })

  return (
    <IndexPage
      header={{ eyebrow: 'Data Apps', title: 'Data apps', subtitle: SUBTITLE }}
      query={{
        data: page.data?.apps,
        isPending: page.isPending,
        isError: page.isError,
        error: page.error,
      }}
      body={{
        columns: dataAppColumns,
        rowKey: (r) => r.slug,
        messages: {
          loading: 'Loading data apps…',
          empty: page.data?.enabled === false ? DISABLED_MESSAGE : NO_APPS_MESSAGE,
          failed: page.error ? 'Failed to load: ' + page.error.message : undefined,
        },
      }}
    />
  )
}
