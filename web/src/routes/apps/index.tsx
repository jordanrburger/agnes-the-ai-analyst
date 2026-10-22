import { useQuery, useQueryClient } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo, useState } from 'react'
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
import { toast } from '../../patterns/toast'
import type { OverflowMenuItem } from '../../patterns'
import {
  AppLink,
  DisplayMenu,
  IndexPage,
  ViewTabs,
  type FacetSelection,
  type IndexView,
} from '../../patterns'

const DISABLED_MESSAGE = (
  <>
    <p>Apps aren&apos;t enabled on this instance.</p>
    <p>
      An admin can turn the feature on by adding a <code>data_apps:</code> block with{' '}
      <code>enabled: true</code> to <code>config/instance.yaml</code>.
    </p>
  </>
)

const NO_APPS_MESSAGE = (
  <>
    <p>No apps yet.</p>
    <p>
      Build one with your coding agent or ask Agnes in chat; the{' '}
      <AppLink href="/documentation/data-apps">Apps guide</AppLink> shows how.
    </p>
  </>
)

export const Route = createFileRoute('/apps/')({
  validateSearch: validateAppsSearch,
  component: AppsIndexRoute,
})

function AppsIndexRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => dataAppsApi(api), [api])
  const search = Route.useSearch()
  const navigate = Route.useNavigate()
  const page = useQuery({ queryKey: ['data-apps'], queryFn: client.list })
  const [term, setTerm] = useState(search.q ?? '')
  const [layout, setLayout] = useState<IndexView>('cards')
  const [creating, setCreating] = useState<NewAppKind | null>(null)
  const [sharing, setSharing] = useState<DataAppRow | null>(null)
  const queryClient = useQueryClient()

  useEffect(() => {
    setTerm(search.q ?? '')
  }, [search.q])

  useEffect(() => {
    if (term === (search.q ?? '')) return
    const timer = window.setTimeout(() => {
      void navigate({
        resetScroll: false,
        search: (prev: AppsSearch) => ({
          ...prev,
          q: term.trim() === '' ? undefined : term.trim(),
        }),
        replace: true,
      })
    }, 250)
    return () => window.clearTimeout(timer)
  }, [term, search.q, navigate])

  const userId = bootstrap.user.id ?? ''
  const kindViews = bootstrap.data_apps_kind_views === true
  const viewIds: readonly ViewId[] = kindViews
    ? VIEW_IDS
    : VIEW_IDS.filter((id) => id !== 'hosted' && id !== 'linked')
  const view: ViewId = search.view && viewIds.includes(search.view as ViewId) ? search.view : 'all'
  const sort: SortId = search.sort ?? 'deployed'
  const all = page.data?.apps
  const inScope = useMemo(
    () => all?.filter((row) => inView(view, row, userId)),
    [all, view, userId],
  )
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
  const viewCount = (id: ViewId) => all?.filter((row) => inView(id, row, userId)).length

  const menuFor = (row: DataAppRow): OverflowMenuItem[] => {
    const items: OverflowMenuItem[] = []
    if (row.reachable) items.push({ label: 'Open ↗', href: row.url })
    items.push({
      label: 'Copy link',
      onSelect: () => {
        void navigator.clipboard
          .writeText(new URL(row.url, window.location.origin).toString())
          .then(() => toast('Link copied', 'success'))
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
          views={viewIds.map((id) => ({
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
        card: (row: DataAppRow) =>
          dataAppCard(row, menuFor(row), () => update({ sel: row.slug }), kindViews),
        view: layout,
        onViewChange: setLayout,
        switchable: false,
      }}
      query={{
        data: rows,
        isPending: page.isPending,
        isError: page.isError,
        error: page.error,
      }}
      body={{
        columns: kindViews ? dataAppColumns : dataAppColumns.filter((c) => c.id !== 'kind'),
        rowKey: (r) => r.slug,
        messages: {
          loading: 'Loading apps…',
          empty: page.data?.enabled === false ? DISABLED_MESSAGE : NO_APPS_MESSAGE,
          failed: page.error ? 'Failed to load: ' + page.error.message : undefined,
        },
      }}
    >
      <AppDetailsPanel
        api={api}
        row={all?.find((row) => row.slug === search.sel) ?? null}
        canManage={all?.find((row) => row.slug === search.sel)?.can_edit === true}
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
