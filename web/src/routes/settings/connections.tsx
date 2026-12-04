import { useQuery, useQueryClient } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useMemo } from 'react'
import { myConnectionsApi, type ConnectBanner } from '../../features/my-connections/api'
import { authorizeHref } from '../../features/my-connections/ConnectionCard'
import { McpIcon } from '../../features/mcp-sources/McpIcon'
import {
  byName,
  byPopularity,
  findTool,
  inView,
  searchText,
  toToolItems,
  usedBy,
  viewCounts,
  type ToolItem,
  type ToolView,
} from '../../features/my-connections/model'
import { NotOffered, TOOL_COLUMNS, toolCard } from '../../features/my-connections/toolCard'
import { chatQuestion, ToolPanel, TryInChat } from '../../features/my-connections/ToolPanel'
import { failureText } from '../../features/user-memory/format'
import { settingsNav, SettingsPending } from '../../features/settings/nav'
import { IndexPage, matchesAllTerms, Note, ViewTabs, useLookNext } from '../../patterns'
import { brandNames } from '../../brand'
import { useValidatedSearch } from '../../useValidatedSearch'

type ConnectionsSearch = {
  connected?: string
  connect_error?: string
  retry?: string
  source?: string
  tool?: string
  view?: Exclude<ToolView, 'all'>
  q?: string
  category?: string
  sort?: 'name'
}

const KEY = ['my-connections'] as const

const VIEWS: { id: ToolView; label: string }[] = [
  { id: 'all', label: 'All' },
  { id: 'connected', label: 'Connected' },
  { id: 'attention', label: 'Needs you' },
]

const EMPTY: Record<ToolView, string> = {
  all: 'No connections are offered to you yet. When your administrator makes one available, it appears here.',
  connected: 'You have not connected anything yet. Pick a connection under All to get started.',
  attention: 'Nothing needs you.',
}

const ORDERINGS = [
  { id: 'popular', label: 'Most popular', compare: byPopularity },
  { id: 'name', label: 'Name', compare: byName },
]

function text(value: unknown): string | undefined {
  return typeof value === 'string' && value ? value : undefined
}

function validateSearch(raw: Record<string, unknown>): ConnectionsSearch {
  const view = text(raw.view)
  return {
    connected: text(raw.connected),
    connect_error: text(raw.connect_error),
    retry: text(raw.retry),
    source: text(raw.source),
    tool: text(raw.tool),
    view: view === 'connected' || view === 'attention' ? view : undefined,
    q: text(raw.q),
    category: text(raw.category),
    sort: text(raw.sort) === 'name' ? 'name' : undefined,
  }
}

export const Route = createFileRoute('/settings/connections')({
  validateSearch,
  pendingComponent: SettingsPending,
  component: MyConnectionsRoute,
})

function ConnectedNote({ banner, brand }: { banner: ConnectBanner; brand: string }) {
  if (!banner.connected_source) return null
  return (
    <Note tone="neutral" id="connect-ok">
      Connected <strong>{banner.connected_name || banner.connected_source}</strong> — {brand} can
      now call it as you.
    </Note>
  )
}

function ErrorNote({ banner }: { banner: ConnectBanner }) {
  if (!banner.connect_error) return null
  const action = banner.retry_source
    ? { label: 'Try again', href: authorizeHref(banner.retry_source), variant: 'primary' as const }
    : banner.connect_error_admin_fix_source
      ? {
          label: 'Register the OAuth client',
          href: `/admin/mcp-sources/${encodeURIComponent(banner.connect_error_admin_fix_source)}`,
          variant: 'primary' as const,
        }
      : undefined
  return (
    <Note tone="warn" id="connect-error" action={action}>
      Connect failed: {banner.connect_error}.
    </Note>
  )
}

function Banner({ banner, brand }: { banner: ConnectBanner; brand: string }) {
  return (
    <>
      <ConnectedNote banner={banner} brand={brand} />
      <ErrorNote banner={banner} />
    </>
  )
}

const splitValues = (raw: string | undefined) => (raw ? raw.split(',') : [])

function MyConnectionsRoute() {
  const lookNext = useLookNext()
  const { api, bootstrap } = Route.useRouteContext()
  const search = useValidatedSearch(Route)
  const navigate = Route.useNavigate()
  const client = useMemo(() => myConnectionsApi(api), [api])
  const queryClient = useQueryClient()
  const brand = brandNames(bootstrap.instance).short
  const params = {
    connected: search.connected,
    connect_error: search.connect_error,
    retry: search.retry,
  }

  const list = useQuery({
    queryKey: [...KEY, params],
    queryFn: () => client.list(params),
  })
  const refresh = () => queryClient.invalidateQueries({ queryKey: KEY })
  const setSearch = (patch: Partial<ConnectionsSearch>) =>
    void navigate({
      search: (prev) => validateSearch({ ...prev, ...patch }),
      replace: true,
      resetScroll: false,
    })
  const open = (tool: string) => setSearch({ tool, source: undefined })

  const items = useMemo(() => (list.data ? toToolItems(list.data) : []), [list.data])
  const offered = items.filter((item) => item.offered)
  const notOffered = list.data?.is_admin
    ? items.filter((item) => !item.offered && matchesAllTerms(searchText(item), search.q ?? ''))
    : []
  const view: ToolView = search.view ?? 'all'
  const counts = viewCounts(offered)
  const shown = offered.filter((item) => inView(item, view))
  const max = Math.max(0, ...offered.map((item) => item.userCount ?? 0))
  const selected = findTool(items, search.tool, search.source)
  const question = selected ? chatQuestion(selected, bootstrap.user.can_chat === true) : null
  const viewHref = (id: ToolView) =>
    id === 'all' ? '/settings/connections' : `/settings/connections?view=${id}`

  return (
    <IndexPage<ToolItem>
      nav={settingsNav(bootstrap, 'connections')}
      header={{
        eyebrow: lookNext ? undefined : 'Settings',
        title: 'Connections',
        subtitle: `Connect your work accounts so ${brand} can help you with email, meetings and your team's tools. Each connection uses your own account.`,
      }}
      views={
        <ViewTabs
          views={VIEWS.map((v) => ({
            id: v.id,
            label: v.label,
            href: viewHref(v.id),
            count:
              list.data && (v.id !== 'attention' || counts.attention > 0)
                ? counts[v.id]
                : undefined,
          }))}
          activeId={view}
          onSelect={(id) =>
            setSearch({ view: id === 'connected' || id === 'attention' ? id : undefined })
          }
        />
      }
      notice={list.data ? <Banner banner={list.data.banner} brand={brand} /> : undefined}
      query={{
        data: list.data ? shown : undefined,
        isPending: list.isPending,
        isError: list.isError,
        error: list.error,
      }}
      search={{
        label: 'Search connections',
        placeholder: 'Search connections',
        value: search.q ?? '',
        onChange: (q) => setSearch({ q }),
        searchText,
      }}
      facets={{
        label: 'Filter connections',
        list: [{ key: 'category', label: 'Category', values: (item) => [item.category] }],
        selection: search.category ? { category: splitValues(search.category) } : {},
        onChange: (next) => setSearch({ category: next.category?.join(',') || undefined }),
      }}
      display={{
        ordering: {
          items: ORDERINGS,
          value: search.sort ?? 'popular',
          onChange: (next) => setSearch({ sort: next === 'name' ? 'name' : undefined }),
        },
      }}
      cards={{ card: toolCard(open, max), defaultView: 'cards', switchable: false }}
      body={{
        columns: TOOL_COLUMNS,
        rowKey: (item) => item.key,
        selectedKey: selected?.key,
        onRowActivate: (item) => open(item.key),
        footer: <NotOffered items={notOffered} />,
        messages: {
          loading: 'Loading your connections…',
          empty: EMPTY[view],
          failed: list.isError ? 'Failed to load: ' + failureText(list.error) : undefined,
        },
      }}
      aside={{
        open: selected !== undefined,
        label: 'Connection details',
        onClose: () => setSearch({ tool: undefined, source: undefined }),
        title: selected?.name ?? '',
        subtitle: selected
          ? [selected.category, selected.userCount !== null ? usedBy(selected.userCount) : null]
              .filter(Boolean)
              .join(' · ')
          : undefined,
        lead: selected ? (
          <McpIcon slug={selected.slug} name={selected.name} hasIcon={selected.hasIcon} size={54} />
        ) : undefined,
        bar: question ? { buttons: <TryInChat question={question} /> } : undefined,
        focusKey: selected?.key,
        holdFocus: Boolean(search.source),
        content: selected ? (
          <ToolPanel
            key={selected.key}
            item={selected}
            brand={brand}
            isAdmin={list.data?.is_admin ?? false}
            client={client}
            onChanged={refresh}
            focusSource={search.source}
          />
        ) : null,
      }}
    />
  )
}
