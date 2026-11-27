import { useQuery, useQueryClient } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo, useRef, useState } from 'react'
import { AppRowMenu } from '../../features/data-apps-index/AppRowMenu'
import { dataAppsApi } from '../../features/data-apps-index/api'
import { SHARING_QUERY_KEYS } from '../../features/data-app-detail/keys'
import { AppDetailsPanel } from '../../features/data-apps-index/AppDetailsPanel'
import {
  LINK_APP_HINT,
  NEW_APP_HINT,
  NewAppDialog,
  type NewAppKind,
} from '../../features/data-apps-index/NewAppDialog'
import { stateLabel } from '../../features/data-apps-index/columns'
import {
  SORT_IDS,
  SORT_LABELS,
  VIEW_DESCRIPTIONS,
  VIEW_IDS,
  VIEW_LABELS,
  appType,
  inView,
  sortApps,
  splitList,
  validateAppsSearch,
  type AppsSearch,
  type SortId,
  type ViewId,
} from '../../features/data-apps-index/state'
import type { DataAppRow } from '../../features/data-apps-index/types'
import {
  APP_PREFIX,
  appDetailsHref,
  appSettingsInAgnesHref,
  appOpenHref,
  appMatches,
  appToRow,
  HOSTING,
  hostingOf,
} from '../../features/artifacts-filters/appRows'
import { AppPreview } from '../../features/artifacts-filters/AppPreview'
import { ArtifactCard, columns, type RowContext } from '../../features/artifacts-filters/columns'
import { DEFAULT_DISPLAY, shows } from '../../features/artifacts-filters/Display'
import { SearchBox } from '../../features/artifacts-filters/SearchBox'
import type { ArtifactRowData } from '../../features/artifacts-filters/types'
import { CollaboratorsEditor } from '../../features/data-app-detail/collaborators'
import { HOSTING_LABEL, hostingWord } from '../../features/data-apps-index/state'
import { ShareDialog } from '../../features/share-dialog/ShareDialog'
import { copyTitledLink } from '../../patterns/useCopy'
import { toast } from '../../patterns/toast'
import {
  AppLink,
  DisplayMenu,
  IndexPage,
  ViewTabs,
  type FacetSelection,
  type IndexView,
} from '../../patterns'
import { useUrlSearchTerm } from '../../patterns/listState'
import { useLookNext } from '../../patterns/look'
import { useNarrow } from '../../patterns/useNarrow'

const DISABLED_MESSAGE = {
  title: 'Apps aren’t turned on here',
  message: (
    <>
      An admin can turn them on by adding a <code>data_apps:</code> block with{' '}
      <code>enabled: true</code> to <code>config/instance.yaml</code>.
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

const appOf = (row: ArtifactRowData) => row.app as DataAppRow

function AppsIndexRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => dataAppsApi(api), [api])
  const search = Route.useSearch()
  const navigate = Route.useNavigate()
  const lookNext = useLookNext()
  const narrow = useNarrow()
  const page = useQuery({ queryKey: ['data-apps'], queryFn: () => client.list() })
  const { term, setTerm } = useUrlSearchTerm()
  const searchRef = useRef<HTMLInputElement | null>(null)
  const [layout, setLayout] = useState<IndexView>('cards')
  const [creating, setCreating] = useState<NewAppKind | null>(null)
  const [sharing, setSharing] = useState<DataAppRow | null>(null)
  const queryClient = useQueryClient()
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== ' ' || event.metaKey || event.ctrlKey || event.altKey) return
      const target = event.target instanceof HTMLElement ? event.target : null
      const id = target?.closest<HTMLElement>('[data-row-title]')?.dataset.rowTitle
      if (!id?.startsWith(APP_PREFIX)) return
      event.preventDefault()
      void navigate({
        resetScroll: false,
        search: (prev: AppsSearch) => ({ ...prev, sel: id.slice(APP_PREFIX.length) }),
      })
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [navigate])

  const userId = bootstrap.user.id ?? ''
  const isAdmin = bootstrap.user.is_admin === true
  const view: ViewId = search.view === 'instance' && !isAdmin ? 'all' : (search.view ?? 'all')
  const sort: SortId = search.sort ?? 'deployed'
  const all = page.data?.apps
  const rows = useMemo(() => {
    if (!all) return undefined
    const inScope = all.filter((row) => inView(view, row, userId))
    const found = lookNext ? inScope.filter((row) => appMatches(row, term)) : inScope
    return sortApps(found, sort).map(appToRow)
  }, [all, view, userId, lookNext, term, sort])
  const selection: FacetSelection = {
    hosting: splitList(search.hosting),
    state: splitList(search.state),
    type: splitList(search.type),
  }
  const update = (patch: Partial<AppsSearch>, replace = false) =>
    void navigate({
      resetScroll: false,
      replace,
      search: (prev: AppsSearch) => ({ ...prev, ...patch }),
    })
  const canDiscuss = bootstrap.user.can_chat !== false
  const inAgnesView = bootstrap.switches?.data_app_viewer === true
  const shownViews = VIEW_IDS.filter((id) => id !== 'instance' || isAdmin)

  const ctx: RowContext = {
    me: userId || null,
    checked: new Set(),
    onCheck: () => undefined,
    detailsHref: (row, hash) =>
      appSettingsInAgnesHref(appOf(row), inAgnesView, hash) ??
      `${appDetailsHref(appOf(row))}${hash ? `#${hash}` : ''}`,
    appOpenHref: (row) => appOpenHref(appOf(row), inAgnesView),
    onWatch: () => undefined,
    onCopyLink: (row) => {
      const link = row.url ?? appOf(row).url
      let href: string
      try {
        href = link ? new URL(link, window.location.origin).toString() : ''
      } catch {
        href = ''
      }
      if (!href) return toast.error('No link to copy')
      void copyTitledLink(href, row.title, { copied: 'Link copied' })
    },
    onSetStatus: () => undefined,
    onTrash: () => undefined,
    onRestore: () => undefined,
    onShare: (row) => setSharing(appOf(row)),
    onQuickLook: (row) => update({ sel: appOf(row).slug }),
    appLook: true,
    show: (property) =>
      shows(DEFAULT_DISPLAY, property, lookNext && layout === 'cards' ? 'grid' : 'list'),
    look: lookNext,
    kinds: true,
    selectable: false,
    hosting: true,
    appMenu: (row) => (
      <AppRowMenu
        api={api}
        row={row}
        canManage={appOf(row).can_edit ?? (appOf(row).owner_user_id === userId || isAdmin)}
        canDiscuss={canDiscuss}
        trashEnabled={bootstrap.switches?.data_app_trash === true}
        shareLink={bootstrap.artifacts?.viewer === true}
      />
    ),
  }

  const openRow = (row: ArtifactRowData) => {
    const inAgnes = appOpenHref(appOf(row), inAgnesView)
    if (inAgnes) window.location.assign(inAgnes)
    else if (row.url) window.open(row.url, '_blank', 'noopener,noreferrer')
    else window.location.assign(ctx.detailsHref(row))
  }

  const headerSearch = lookNext ? (
    <div className="fbar__search page-search" role="search">
      <SearchBox
        q={term || undefined}
        label="Find apps"
        placeholder="Find apps"
        inputRef={searchRef}
        onCommit={setTerm}
      />
    </div>
  ) : undefined

  return (
    <IndexPage<ArtifactRowData>
      header={{
        title: 'Apps',
        count: lookNext ? 'auto' : undefined,
        subtitle: lookNext ? undefined : VIEW_DESCRIPTIONS[view],
        secondaryAction: headerSearch,
      }}
      primaryAction={{
        label: 'New',
        menu: [
          {
            label: 'New app',
            onClick: () => setCreating('hosted'),
            hint: NEW_APP_HINT,
          },
          {
            label: 'Link an app',
            onClick: () => setCreating('linked'),
            hint: LINK_APP_HINT,
          },
        ],
      }}
      views={
        <ViewTabs
          views={shownViews.map((id) => ({
            id,
            label: VIEW_LABELS[id],
            href: id === 'all' ? '/apps' : `/apps?view=${id}`,
          }))}
          activeId={view}
          onSelect={(id) => update({ view: id === 'all' ? undefined : (id as AppsSearch['view']) })}
          compact={lookNext}
          narrow={narrow}
        />
      }
      search={
        lookNext
          ? {
              label: 'Find apps',
              value: term,
              onChange: setTerm,
              server: true,
              drawn: { inputRef: searchRef },
            }
          : {
              label: 'Search apps',
              placeholder: 'Search titles and text',
              value: term,
              onChange: setTerm,
              searchText: (row) => {
                const app = appOf(row)
                return [app.name, app.slug, app.effective_description, app.owner_email]
              },
            }
      }
      facets={{
        label: 'Filter apps',
        noun: 'app',
        list: [
          {
            key: 'hosting',
            label: HOSTING_LABEL,
            values: (row: ArtifactRowData) => [hostingOf(appOf(row))],
            display: hostingWord,
            order: HOSTING,
          },
          {
            key: 'state',
            label: 'State',
            values: (row: ArtifactRowData) =>
              appOf(row).kind === 'linked' ? [] : [stateLabel(appOf(row))],
          },
          {
            key: 'type',
            label: 'Type',
            values: (row: ArtifactRowData) => [appType(appOf(row))],
          },
        ],
        selection,
        onChange: (next: FacetSelection) =>
          update({
            hosting: (next.hosting ?? []).join(',') || undefined,
            state: (next.state ?? []).join(',') || undefined,
            type: (next.type ?? []).join(',') || undefined,
          }),
      }}
      display={
        <DisplayMenu
          compact={lookNext || undefined}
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
        card: (row: ArtifactRowData) => (
          <ArtifactCard row={row} ctx={ctx} preview={<AppPreview row={row} />} />
        ),
        view: layout,
        onViewChange: setLayout,
        switchable: false,
        className: lookNext ? 'artifact-cards' : undefined,
      }}
      query={{
        data: rows,
        isPending: page.isPending,
        isError: page.isError,
        error: page.error,
      }}
      body={{
        columns: columns(ctx),
        rowKey: (r) => r.id,
        onRowActivate: openRow,
        tableExtraClassName: lookNext ? 'data-table--fixed' : undefined,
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
        openHref={(() => {
          const sel = all?.find((row) => row.slug === search.sel)
          return sel ? appOpenHref(sel, inAgnesView) : null
        })()}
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
