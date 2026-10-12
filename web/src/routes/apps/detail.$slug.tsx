import { createFileRoute } from '@tanstack/react-router'
import { useEffect } from 'react'
import { useQuery } from '@tanstack/react-query'
import { detailBackFor } from '../../bootstrap'
import { DetailPage, Note } from '../../patterns'
import { useFormSections } from '../../patterns/FormPage'
import { StateView } from '../../patterns/StateView'
import { dataAppDetailApi } from '../../features/data-app-detail/api'
import { useDataAppHeaderActions } from '../../features/data-app-detail/headerActions'
import { DETAIL_QUERY_KEY } from '../../features/data-app-detail/keys'
import { appFacts, appStatus } from '../../features/data-app-detail/present'
import { asideSections, mainSections } from '../../features/data-app-detail/sections'
import type { DataAppDetail } from '../../features/data-app-detail/types'

const FALLBACK_BACK = { href: '/library?section=data_app', label: 'All data apps' }

export const Route = createFileRoute('/apps/detail/$slug')({
  component: DataAppDetailRoute,
})

function DataAppDetailRoute() {
  const { slug } = Route.useParams()
  const { api, bootstrap } = Route.useRouteContext()
  const client = dataAppDetailApi(api)

  const query = useQuery({
    queryKey: DETAIL_QUERY_KEY(slug),
    queryFn: () => client.get(slug),
  })

  useEffect(() => {
    if (query.data) {
      document.title = `${query.data.name} — Data apps — ${bootstrap.instance.name}`
    }
  }, [query.data, bootstrap.instance.name])

  const canManage =
    query.data !== undefined &&
    (query.data.owner_user_id === bootstrap.user.id || bootstrap.user.is_admin)

  const form = useFormSections()
  const actions = useDataAppHeaderActions(api, slug, query.data, canManage)
  const back = detailBackFor(bootstrap, `/apps/detail/${slug}`) ?? FALLBACK_BACK

  return (
    <DetailPage<DataAppDetail>
      query={query}
      header={(app) => ({
        eyebrow: 'Data app',
        title: app.name,
        subtitle: app.effective_description || undefined,
        back,
        status: appStatus(app),
        facts: appFacts(app),
        primaryAction: actions?.primaryAction,
        secondaryAction: actions?.secondaryAction,
        menu: actions?.menu,
      })}
      notes={(app) => (app.state_detail ? <Note tone="warn">{app.state_detail}</Note> : null)}
      sections={(app) =>
        mainSections(app, { api, canManage, isAdmin: bootstrap.user.is_admin, form })
      }
      aside={asideSections}
      loading="Loading data app…"
      failed={<StateView state="failed" message="Failed to load this data app." />}
      notFound={<StateView state="not_found" message="This data app no longer exists." />}
    >
      {form.guard}
      {actions?.dialog}
    </DetailPage>
  )
}
