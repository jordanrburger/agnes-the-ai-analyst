import { useQueryClient } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useMemo, useState } from 'react'
import { AppRowMenu } from '../../features/data-apps-index/AppRowMenu'
import { dataAppsApi } from '../../features/data-apps-index/api'
import { SHARING_QUERY_KEYS } from '../../features/data-app-detail/keys'
import {
  LINK_APP_HINT,
  newAppHint,
  NewAppDialog,
  type NewAppKind,
} from '../../features/data-apps-index/NewAppDialog'
import {
  SORT_IDS,
  SORT_LABELS,
  VIEW_DESCRIPTIONS,
  VIEW_IDS,
  VIEW_LABELS,
  inView,
  sortApps,
  validateAppsSearch,
  type AppsSearch,
  type SortId,
  type ViewId,
} from '../../features/data-apps-index/state'
import type { DataAppRow } from '../../features/data-apps-index/types'
import { useAppsList } from '../../features/data-apps-index/useAppsList'
import {
  appDetailsHref,
  appOpenHref,
  appSettingsInAgnesHref,
} from '../../features/artifacts-filters/appRows'
import type { ArtifactRowData } from '../../features/artifacts-filters/types'
import { CollaboratorsEditor } from '../../features/data-app-detail/collaborators'
import { AppOfferBanners } from '../../features/ownership-transfer/AppOfferBanner'
import { ShareDialog } from '../../features/share-dialog/ShareDialog'
import { AppLink, IndexPage } from '../../patterns'
import { useValidatedSearch } from '../../useValidatedSearch'
import { useBrand } from '../../brand'

const DISABLED_MESSAGE = {
  title: 'Apps aren’t turned on here',
  message: (
    <>
      An admin can turn them on by adding a <code>data_apps:</code> block with{' '}
      <code>enabled: true</code> to <code>config/instance.yaml</code>.
    </>
  ),
}

const noAppsMessage = (brand: string) => ({
  title: 'No apps yet',
  message: (
    <>
      Build one with your coding agent or ask {brand} in chat. The{' '}
      <AppLink href="/documentation/data-apps">Apps guide</AppLink> shows how.
    </>
  ),
})

export const Route = createFileRoute('/apps/')({
  validateSearch: validateAppsSearch,
  component: AppsIndexRoute,
})

function AppsIndexRoute() {
  const brand = useBrand()
  const { api, bootstrap } = Route.useRouteContext()
  const search = useValidatedSearch(Route)
  const navigate = Route.useNavigate()
  const queryClient = useQueryClient()
  const client = useMemo(() => dataAppsApi(api), [api])
  const [creating, setCreating] = useState<NewAppKind | null>(null)
  const [sharing, setSharing] = useState<DataAppRow | null>(null)
  const userId = bootstrap.user.id ?? ''
  const isAdmin = bootstrap.user.is_admin === true
  const canDiscuss = bootstrap.user.can_chat !== false
  const inAgnesView = bootstrap.switches?.data_app_viewer === true
  const view: ViewId = search.view === 'instance' && !isAdmin ? 'all' : (search.view ?? 'all')
  const update = (patch: Partial<AppsSearch>, replace = false) =>
    void navigate({
      resetScroll: false,
      replace,
      search: (prev: AppsSearch) => ({ ...prev, ...patch }),
    })
  const source = useMemo(
    () => ({ queryKey: ['data-apps'] as const, load: () => client.list() }),
    [client],
  )

  const list = useAppsList({
    api,
    userId,
    search,
    update,
    source,
    title: 'Apps',
    subtitle: VIEW_DESCRIPTIONS[view],
    views: {
      items: VIEW_IDS.filter((id) => id !== 'instance' || isAdmin).map((id) => ({
        id,
        label: VIEW_LABELS[id],
        href: id === 'all' ? '/apps' : `/apps?view=${id}`,
        keep: (app) => inView(id, app, userId),
      })),
      active: view,
      onSelect: (id) => update({ view: id === 'all' ? undefined : (id as AppsSearch['view']) }),
    },
    primaryAction: {
      label: 'New',
      menu: [
        { label: 'New app', onClick: () => setCreating('hosted'), hint: newAppHint(brand.full) },
        { label: 'Link an app', onClick: () => setCreating('linked'), hint: LINK_APP_HINT },
      ],
    },
    notice: <AppOfferBanners api={api} />,
    messages: { empty: noAppsMessage(brand.full), disabled: DISABLED_MESSAGE },
    ordering: {
      items: SORT_IDS.map((id) => ({ value: id, label: SORT_LABELS[id] })),
      fallback: 'deployed',
      sort: (apps, id) => sortApps(apps, id as SortId),
    },
    detailsHref: appDetailsHref,
    openHref: (app) => appOpenHref(app, inAgnesView),
    settingsHref: (app, hash) => appSettingsInAgnesHref(app, inAgnesView, hash),
    canManage: (app) => app.can_edit === true,
    onShare: setSharing,
    rowMenu: (row) => {
      const app = row.app as DataAppRow
      return (
        <AppRowMenu
          api={api}
          row={row}
          canManage={app.can_edit ?? (app.owner_user_id === userId || isAdmin)}
          canDiscuss={canDiscuss}
          trashEnabled={bootstrap.switches?.data_app_trash === true}
          shareLink={bootstrap.artifacts?.viewer === true}
        />
      )
    },
  })

  return (
    <IndexPage<ArtifactRowData> {...list.props} search={list.search}>
      {list.body}
      {sharing && (
        <ShareDialog
          api={api}
          request={{ resourceType: 'data_app', resourceId: sharing.slug, title: sharing.name }}
          onClose={() => setSharing(null)}
          onDeclinesSeen={() => undefined}
          extra={<CollaboratorsEditor api={api} slug={sharing.slug} />}
          onSaved={() => {
            for (const queryKey of SHARING_QUERY_KEYS(sharing.slug)) {
              void queryClient.invalidateQueries({ queryKey })
            }
            setSharing(null)
          }}
        />
      )}
      <NewAppDialog
        api={api}
        kind={creating}
        onClose={() => setCreating(null)}
        onCreated={(slug) => {
          setCreating(null)
          void queryClient.invalidateQueries({ queryKey: ['data-apps'] })
          void navigate({ to: '/apps/detail/$slug', params: { slug } })
        }}
      />
    </IndexPage>
  )
}
