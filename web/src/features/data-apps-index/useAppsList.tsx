import { useQuery } from '@tanstack/react-query'
import { useEffect, useMemo, useRef, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import {
  APP_PREFIX,
  appMatches,
  appSearchText,
  appToRow,
  HOSTING,
  hostingOf,
} from '../artifacts-filters/appRows'
import { AppPreview } from '../artifacts-filters/AppPreview'
import { ArtifactCard, columns, type RowContext } from '../artifacts-filters/columns'
import { DEFAULT_DISPLAY, shows } from '../artifacts-filters/Display'
import { SearchBox } from '../artifacts-filters/SearchBox'
import type { ArtifactRowData } from '../artifacts-filters/types'
import {
  DisplayMenu,
  ViewTabs,
  type Column,
  type FacetSelection,
  type IndexPageProps,
  type IndexPageSingle,
  type IndexSearch,
  type IndexServerSearch,
  type IndexView,
  type OverflowMenuItem,
  type PrimaryAction,
  type StateMessage,
} from '../../patterns'
import { useUrlSearchTerm } from '../../patterns/listState'
import { useLookNext } from '../../patterns/look'
import { toast } from '../../patterns/toast'
import { useNarrow } from '../../patterns/useNarrow'
import { copyTitledLink } from '../../patterns/useCopy'
import { AppDetailsPanel } from './AppDetailsPanel'
import type { DataAppsPage } from './api'
import { stateLabel } from './columns'
import { HOSTING_LABEL, hostingWord, splitList, type AppsSearch } from './state'
import type { AppListApp } from './types'

export interface AppsListSource {
  queryKey: readonly unknown[]
  load: () => Promise<DataAppsPage>
}

export interface AppsListViews {
  items: { id: string; label: string; href: string; keep: (app: AppListApp) => boolean }[]
  active: string
  onSelect: (id: string) => void
}

export interface AppsListOrdering {
  items: { value: string; label: string }[]
  fallback: string
  sort: (apps: AppListApp[], id: string) => AppListApp[]
}

export interface AppsListFacet {
  key: string
  label: string
  values: (app: AppListApp) => string[]
  order?: readonly string[]
}

export interface AppsListPanel {
  menu?: (app: AppListApp) => OverflowMenuItem[]
  facts?: (app: AppListApp) => ReactNode
}

export interface AppsListConfig {
  api: ApiClient
  userId: string
  search: AppsSearch
  update: (patch: Partial<AppsSearch>, replace?: boolean) => void
  source: AppsListSource
  title: string
  subtitle?: string
  views?: AppsListViews
  primaryAction?: PrimaryAction
  messages: { empty: ReactNode | StateMessage; disabled?: ReactNode | StateMessage }
  ordering: AppsListOrdering
  extraFacets?: AppsListFacet[]
  extraColumns?: Column<ArtifactRowData>[]
  detailsHref: (app: AppListApp) => string
  openHref?: (app: AppListApp) => string | null
  settingsHref?: (app: AppListApp, hash?: string) => string | null
  canManage: (app: AppListApp) => boolean
  rowMenu: (row: ArtifactRowData) => ReactNode
  onShare?: (app: AppListApp) => void
  panel?: AppsListPanel
  notice?: ReactNode
}

const appOf = (row: ArtifactRowData) => row.app as AppListApp

type ListProps = Omit<IndexPageSingle<ArtifactRowData>, 'search'> &
  Pick<IndexPageProps<ArtifactRowData>, 'header' | 'primaryAction' | 'views' | 'notice'>

export function useAppsList(config: AppsListConfig): {
  props: ListProps
  search: IndexSearch<ArtifactRowData> | IndexServerSearch
  body: ReactNode
  apps: AppListApp[] | undefined
} {
  const {
    api,
    userId,
    search,
    update,
    source,
    views,
    ordering,
    extraFacets = [],
    extraColumns = [],
  } = config
  const lookNext = useLookNext()
  const narrow = useNarrow()
  const page = useQuery({ queryKey: source.queryKey, queryFn: source.load })
  const { term, setTerm } = useUrlSearchTerm('q', { search })
  const searchRef = useRef<HTMLInputElement | null>(null)
  const layout: IndexView = search.layout === 'list' ? 'table' : 'cards'
  const setLayout = (next: IndexView) =>
    update({ layout: next === 'table' ? 'list' : undefined }, true)

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== ' ' || event.metaKey || event.ctrlKey || event.altKey) return
      const target = event.target instanceof HTMLElement ? event.target : null
      const id = target?.closest<HTMLElement>('[data-row-title]')?.dataset.rowTitle
      if (!id?.startsWith(APP_PREFIX)) return
      event.preventDefault()
      update({ sel: id.slice(APP_PREFIX.length) })
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [update])

  const sort = search.sort ?? ordering.fallback
  const all = page.data?.apps as AppListApp[] | undefined
  const keep = views?.items.find((item) => item.id === views.active)?.keep
  const rows = useMemo(() => {
    if (!all) return undefined
    const inScope = keep ? all.filter(keep) : all
    const found = lookNext ? inScope.filter((app) => appMatches(app, term)) : inScope
    return ordering.sort(found, sort).map(appToRow)
  }, [all, keep, lookNext, term, ordering, sort])

  const facetKeys = ['hosting', 'state', ...extraFacets.map((facet) => facet.key)]
  const selection: FacetSelection = Object.fromEntries(
    facetKeys.map((key) => [key, splitList(search[key as keyof AppsSearch] as string | undefined)]),
  )

  const ctx: RowContext = {
    me: userId || null,
    cardDate: sort === 'created' ? 'created' : 'edited',
    checked: new Set(),
    onCheck: () => undefined,
    detailsHref: (row, hash) =>
      config.settingsHref?.(appOf(row), hash) ??
      `${config.detailsHref(appOf(row))}${hash ? `#${hash}` : ''}`,
    appOpenHref: config.openHref ? (row) => config.openHref?.(appOf(row)) ?? null : undefined,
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
    onShare: config.onShare ? (row) => config.onShare?.(appOf(row)) : undefined,
    onQuickLook: (row) => update({ sel: appOf(row).slug }),
    appLook: true,
    show: (property) =>
      shows(DEFAULT_DISPLAY, property, lookNext && layout === 'cards' ? 'grid' : 'list'),
    look: lookNext,
    kinds: true,
    selectable: false,
    hosting: true,
    rowMenu: config.rowMenu,
  }

  const openRow = (row: ArtifactRowData) => {
    const inAgnes = config.openHref?.(appOf(row)) ?? null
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

  const baseColumns = columns(ctx)
  const tail = baseColumns.length - 1
  const tableColumns = [...baseColumns.slice(0, tail), ...extraColumns, ...baseColumns.slice(tail)]
  const selected = all?.find((app) => app.slug === search.sel) ?? null

  const toolbarSearch = lookNext
    ? {
        label: 'Find apps',
        value: term,
        onChange: setTerm,
        server: true as const,
        drawn: { inputRef: searchRef },
      }
    : {
        label: 'Search apps',
        placeholder: 'Search titles and text',
        value: term,
        onChange: setTerm,
        searchText: (row: ArtifactRowData) => appSearchText(appOf(row)),
      }

  const props: ListProps = {
    header: {
      title: config.title,
      count: lookNext ? 'auto' : undefined,
      subtitle: lookNext && views ? undefined : config.subtitle,
      secondaryAction: headerSearch,
    },
    primaryAction: config.primaryAction,
    notice: config.notice,
    views: views ? (
      <ViewTabs
        views={views.items.map(({ id, label, href }) => ({ id, label, href }))}
        activeId={views.active}
        onSelect={views.onSelect}
        compact={lookNext}
        narrow={narrow}
      />
    ) : undefined,
    facets: {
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
            appOf(row).trashed_at
              ? ['In trash']
              : appOf(row).kind === 'linked'
                ? []
                : [stateLabel(appOf(row))],
        },
        ...extraFacets.map((facet) => ({
          key: facet.key,
          label: facet.label,
          values: (row: ArtifactRowData) => facet.values(appOf(row)),
          ...(facet.order && { order: facet.order }),
        })),
      ],
      selection,
      onChange: (next: FacetSelection) =>
        update(
          Object.fromEntries(
            facetKeys.map((key) => [key, (next[key] ?? []).join(',') || undefined]),
          ),
        ),
    },
    display: (
      <DisplayMenu
        compact={lookNext || undefined}
        layout={{
          value: layout === 'cards' ? 'grid' : 'list',
          onChange: (next) => setLayout(next === 'grid' ? 'cards' : 'table'),
        }}
        ordering={{
          items: ordering.items,
          value: sort,
          onChange: (next) => update({ sort: next === ordering.fallback ? undefined : next }),
        }}
      />
    ),
    cards: {
      card: (row: ArtifactRowData) => (
        <ArtifactCard row={row} ctx={ctx} preview={<AppPreview row={row} />} />
      ),
      view: layout,
      onViewChange: setLayout,
      switchable: false,
      className: lookNext ? 'artifact-cards' : undefined,
    },
    query: {
      data: rows,
      isPending: page.isPending,
      isError: page.isError,
      error: page.error,
    },
    body: {
      columns: tableColumns,
      rowKey: (r) => r.id,
      onRowActivate: openRow,
      tableExtraClassName: lookNext ? 'data-table--fixed' : undefined,
      messages: {
        loading: 'Loading apps…',
        empty:
          page.data?.enabled === false && config.messages.disabled
            ? config.messages.disabled
            : config.messages.empty,
        failed: page.error ? 'Failed to load: ' + page.error.message : undefined,
      },
    },
  }

  const body = (
    <AppDetailsPanel
      api={api}
      row={selected}
      canManage={selected ? config.canManage(selected) : false}
      openHref={selected ? (config.openHref?.(selected) ?? null) : null}
      onClose={() => update({ sel: undefined })}
      onShare={config.onShare as ((app: AppListApp) => void) | undefined}
      detailsHref={config.detailsHref}
      menu={config.panel?.menu as ((app: AppListApp) => OverflowMenuItem[]) | undefined}
      facts={config.panel?.facts as ((app: AppListApp) => ReactNode) | undefined}
    />
  )

  return { props, search: toolbarSearch, body, apps: all }
}
