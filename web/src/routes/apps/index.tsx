import { useQuery, useQueryClient } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useMemo, useState } from 'react'
import { dataAppsApi } from '../../features/data-apps-index/api'
import { SHARING_QUERY_KEYS } from '../../features/data-app-detail/keys'
import { AppDetailsPanel } from '../../features/data-apps-index/AppDetailsPanel'
import { NewAppDialog, type NewAppKind } from '../../features/data-apps-index/NewAppDialog'
import { dataAppCard, dataAppColumns, stateLabel } from '../../features/data-apps-index/columns'
import {
  SORT_IDS,
  SORT_LABELS,
  VIEW_DESCRIPTIONS,
  VIEW_IDS,
  VIEW_LABELS,
  inView,
  sortApps,
  splitList,
  validateAppsSearch,
  type AppsSearch,
  type SortId,
  type ViewId,
} from '../../features/data-apps-index/state'
import type { DataAppRow } from '../../features/data-apps-index/types'
import { CollaboratorsEditor } from '../../features/data-app-detail/collaborators'
import { ShareDialog } from '../../features/share-dialog/ShareDialog'
import { copyText } from '../../patterns/useCopy'
import type { OverflowMenuItem } from '../../patterns'
import {
  AppLink,
  DisplayMenu,
  IndexPage,
  ViewTabs,
  type FacetSelection,
  type IndexView,
} from '../../patterns'
import { useUrlSearchTerm } from '../../patterns/listState'

const DISABLED_MESSAGE = {
  title: 'Apps aren’t turned on here',
  message: (
    <>
      An admin can turn them on by adding a <code>data_apps:</code> block with{' '}
      <code>enabled: true</code> to <code>config/instance.yaml</code>.
    </>
  ),
}

const NO_SERVICE_APPS_MESSAGE = {
  title: 'No service apps',
  message: (
    <>
      An admin runs an app as a service account from the app’s Data identity section. The{' '}
      <AppLink href="/documentation/service-accounts">Service accounts guide</AppLink> shows how.
    </>
  ),
}

const NO_APPS_MESSAGE = {
  title: 'No apps yet',
  message: (
    <>
      Build one with your coding agent or ask Agnes in chat. The{' '}
      <AppLink href="/documentation/data-apps">Apps guide</AppLink> shows how.
    </>
  ),
}

export const Route = createFileRoute('/apps/')({
  validateSearch: validateAppsSearch,
  component: AppsIndexRoute,
})

function AppsIndexRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => dataAppsApi(api), [api])
  const search = Route.useSearch()
  const navigate = Route.useNavigate()
  const page = useQuery({ queryKey: ['data-apps'], queryFn: () => client.list() })
  const serviceApps = useQuery({
    queryKey: ['data-apps', 'service'],
    queryFn: () => client.listServiceApps(),
  })
  const { term, setTerm } = useUrlSearchTerm()
  const [layout, setLayout] = useState<IndexView>('cards')
  const [creating, setCreating] = useState<NewAppKind | null>(null)
  const [sharing, setSharing] = useState<DataAppRow | null>(null)
  const queryClient = useQueryClient()

  const userId = bootstrap.user.id ?? ''
  const view: ViewId = search.view ?? 'all'
  const sort: SortId = search.sort ?? 'deployed'
  const all = page.data?.apps
  const service = serviceApps.data
  const listQuery = view === 'service' ? serviceApps : page
  const inScope = useMemo(
    () => (view === 'service' ? service : all)?.filter((row) => inView(view, row, userId)),
    [all, service, view, userId],
  )
  const selected =
    all?.find((row) => row.slug === search.sel) ??
    service?.find((row) => row.slug === search.sel) ??
    null
  const rows = useMemo(() => (inScope ? sortApps(inScope, sort) : undefined), [inScope, sort])
  const selection: FacetSelection = {
    state: splitList(search.state),
  }
  const update = (patch: Partial<AppsSearch>, replace = false) =>
    void navigate({
      resetScroll: false,
      replace,
      search: (prev: AppsSearch) => ({ ...prev, ...patch }),
    })
  const viewCount = (id: ViewId) =>
    id === 'service' ? service?.length : all?.filter((row) => inView(id, row, userId)).length
  const shownViews = VIEW_IDS.filter(
    (id) => id !== 'service' || view === 'service' || (service?.length ?? 0) > 0,
  )

  const menuFor = (row: DataAppRow): OverflowMenuItem[] => {
    const items: OverflowMenuItem[] = []
    if (row.reachable) items.push({ label: 'Open ↗', href: row.url })
    items.push({
      label: 'Copy link',
      onSelect: () => {
        void copyText(new URL(row.url, window.location.origin).toString(), {
          copied: 'Link copied',
        })
      },
    })
    if (row.kind === 'hosted' && (row.owner_user_id === userId || bootstrap.user.is_admin)) {
      items.push({ label: 'Share…', onSelect: () => setSharing(row) })
    }
    return items
  }

  return (
    <IndexPage<DataAppRow>
      header={{
        title: 'Apps',
        subtitle: VIEW_DESCRIPTIONS[view],
      }}
      primaryAction={{
        label: 'New',
        menu: [
          { label: 'New app', onClick: () => setCreating('hosted') },
          { label: 'Link an external app', onClick: () => setCreating('linked') },
        ],
      }}
      views={
        <ViewTabs
          views={shownViews.map((id) => ({
            id,
            label: VIEW_LABELS[id],
            count: viewCount(id),
            countTone: 'info' as const,
            href: id === 'all' ? '/apps' : `/apps?view=${id}`,
          }))}
          activeId={view}
          onSelect={(id) => update({ view: id === 'all' ? undefined : (id as AppsSearch['view']) })}
        />
      }
      search={{
        label: 'Search apps',
        placeholder: 'Search titles and text',
        value: term,
        onChange: setTerm,
        searchText: (row) => [row.name, row.slug, row.effective_description, row.owner_email],
      }}
      facets={{
        label: 'Filter apps',
        noun: 'app',
        list: [
          {
            key: 'state',
            label: 'State',
            values: (row: DataAppRow) => (row.kind === 'linked' ? [] : [stateLabel(row)]),
          },
        ],
        selection,
        onChange: (next: FacetSelection) =>
          update({
            state: (next.state ?? []).join(',') || undefined,
          }),
      }}
      display={
        <DisplayMenu
          layout={{
            value: layout === 'cards' ? 'grid' : 'list',
            onChange: (next) => setLayout(next === 'grid' ? 'cards' : 'table'),
          }}
          ordering={{
            items: SORT_IDS.map((id) => ({ value: id, label: SORT_LABELS[id] })),
            value: sort,
            onChange: (next) =>
              update({ sort: next === 'deployed' ? undefined : (next as AppsSearch['sort']) }),
          }}
        />
      }
      cards={{
        card: (row: DataAppRow) => dataAppCard(row, menuFor(row), () => update({ sel: row.slug })),
        view: layout,
        onViewChange: setLayout,
        switchable: false,
      }}
      query={{
        data: rows,
        isPending: listQuery.isPending,
        isError: listQuery.isError,
        error: listQuery.error,
      }}
      body={{
        columns: dataAppColumns,
        rowKey: (r) => r.slug,
        messages: {
          loading: 'Loading apps…',
          empty:
            page.data?.enabled === false
              ? DISABLED_MESSAGE
              : view === 'service'
                ? NO_SERVICE_APPS_MESSAGE
                : NO_APPS_MESSAGE,
          failed: listQuery.error ? 'Failed to load: ' + listQuery.error.message : undefined,
        },
      }}
    >
      <AppDetailsPanel
        api={api}
        row={selected}
        canManage={selected?.can_edit === true}
        onClose={() => update({ sel: undefined })}
        onShare={(row) => setSharing(row)}
      />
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
