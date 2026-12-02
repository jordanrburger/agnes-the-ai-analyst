import { createFileRoute } from '@tanstack/react-router'
import {
  ADMIN_COLUMNS,
  ADMIN_FACETS,
  ADMIN_ORDERING,
  AdminFacts,
  validateAdminAppsSearch,
} from '../../features/admin-apps/model'
import { useAdminAppsActions } from '../../features/admin-apps/useAdminAppsActions'
import { appDetailPage } from '../../features/data-app-detail/paths'
import { useAppsList } from '../../features/data-apps-index/useAppsList'
import type { AppsSearch } from '../../features/data-apps-index/state'
import type { ArtifactRowData } from '../../features/artifacts-filters/types'
import { IndexPage } from '../../patterns'
import { useValidatedSearch } from '../../useValidatedSearch'

export const Route = createFileRoute('/admin/apps')({
  validateSearch: validateAdminAppsSearch,
  component: AdminAppsRoute,
})

function AdminAppsRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const search: AppsSearch = useValidatedSearch(Route)
  const navigate = Route.useNavigate()
  const admin = useAdminAppsActions(api, bootstrap)
  const list = useAppsList({
    api,
    userId: bootstrap.user.id ?? '',
    search,
    update: (patch, replace = true) =>
      void navigate({
        resetScroll: false,
        replace,
        search: (prev: AppsSearch) => ({ ...prev, ...patch }),
      }),
    source: admin.source,
    title: 'Apps',
    subtitle:
      'Every app on this instance, whoever owns it. Service apps are managed here; people see one in Apps only when it is shared with them.',
    primaryAction: admin.primaryAction,
    messages: { empty: <p>No apps on this instance yet.</p> },
    ordering: ADMIN_ORDERING,
    extraFacets: ADMIN_FACETS,
    extraColumns: ADMIN_COLUMNS,
    detailsHref: (app) => appDetailPage(app.slug, true),
    canManage: () => true,
    rowMenu: admin.rowMenu,
    panel: { menu: admin.panelMenu, facts: (app) => <AdminFacts app={app} /> },
  })
  return (
    <IndexPage<ArtifactRowData> {...list.props} search={list.search}>
      {list.body}
      {admin.dialogs}
    </IndexPage>
  )
}
