import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { applyFacets } from '../../patterns/facets'
import { toast } from '../../patterns/toast'
import {
  BulkBar,
  ConfirmAction,
  ConversationList,
  IndexPage,
  matchesAllTerms,
  ViewTabs,
  type DisplayLayout,
  type FacetSelection,
} from '../../patterns'
import type { IndexAsk } from '../../patterns/AskSearch'
import { chatsApi } from '../../features/chats/api'
import {
  chatAskSearch,
  chatAskVocabulary,
  chatFacets,
  chatGroups,
  chatSearchText,
  inView,
  ORDERINGS,
  viewCounts,
  VIEWS,
} from '../../features/chats/filter'
import {
  chatColumns,
  chatListContent,
  rowMenuItems,
  SearchAllButton,
} from '../../features/chats/parts'
import { RenameField } from '../../features/chats/RenameField'
import type { ChatRow, ChatView } from '../../features/chats/types'

type ChatsSearch = {
  view?: Exclude<ChatView, 'active'>
  q?: string
  sort?: string
  agent?: string
  source?: string
  active?: string
}

function text(value: unknown): string | undefined {
  return typeof value === 'string' && value ? value : undefined
}

function validateSearch(raw: Record<string, unknown>): ChatsSearch {
  const view = VIEWS.find((v) => v.id === raw.view)?.id
  return {
    view: view === 'active' ? undefined : view,
    q: text(raw.q),
    sort: ORDERINGS.some((o) => o.id === raw.sort && o.id !== 'recent')
      ? text(raw.sort)
      : undefined,
    agent: text(raw.agent),
    source: text(raw.source),
    active: text(raw.active),
  }
}

const splitValues = (raw: string | undefined) => (raw ? raw.split(',') : [])

export const Route = createFileRoute('/chats/')({
  validateSearch,
  component: ChatsRoute,
})

const QUERY_KEY = ['chats', 'overview'] as const

const SUBJECT = 'Every conversation with your agents.'

const LAYOUT_KEY = 'agnes.chats.layout'
const LAYOUTS: readonly DisplayLayout[] = ['list', 'table']

function readLayout(): DisplayLayout {
  try {
    return window.localStorage.getItem(LAYOUT_KEY) === 'table' ? 'table' : 'list'
  } catch {
    return 'list'
  }
}

function writeLayout(layout: DisplayLayout) {
  try {
    window.localStorage.setItem(LAYOUT_KEY, layout)
  } catch {
    return
  }
}

function noun(count: number): string {
  return count === 1 ? 'conversation' : 'conversations'
}

function ChatsRoute() {
  const { api } = Route.useRouteContext()
  const search = Route.useSearch()
  const navigate = Route.useNavigate()
  const client = useMemo(() => chatsApi(api), [api])
  const queryClient = useQueryClient()

  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set())
  const [renaming, setRenaming] = useState<ChatRow | null>(null)
  const [renameValue, setRenameValue] = useState('')
  const [deleting, setDeleting] = useState<ChatRow[]>([])
  const [busy, setBusy] = useState(false)
  const [layout, setLayout] = useState<DisplayLayout>(readLayout)

  const overview = useQuery({ queryKey: QUERY_KEY, queryFn: client.overview })

  useEffect(() => {
    if (overview.error) toast('Failed to load: ' + overview.error.message, 'error')
  }, [overview.error])

  const setSearch = (patch: Partial<ChatsSearch>) =>
    void navigate({
      search: (prev) => validateSearch({ ...prev, ...patch }),
      replace: true,
      resetScroll: false,
    })

  const view: ChatView = search.view ?? 'active'
  const term = search.q ?? ''
  const list = overview.data
  const all = useMemo(() => list?.rows ?? [], [list])
  const counts = useMemo(() => viewCounts(all), [all])
  const rows = useMemo(() => all.filter((r) => inView(r, view)), [all, view])
  const facetSelection: FacetSelection = {
    ...(search.agent ? { agent: splitValues(search.agent) } : {}),
    ...(search.source ? { surface: splitValues(search.source) } : {}),
    ...(search.active ? { active: splitValues(search.active) } : {}),
  }
  const now = useMemo(
    () => new Date(overview.dataUpdatedAt || Date.now()),
    [overview.dataUpdatedAt],
  )
  const facets = chatFacets(list, now, facetSelection)
  const ask: IndexAsk = {
    vocabulary: chatAskVocabulary(list),
    apply: (intent) => {
      setSelected(new Set())
      setSearch(chatAskSearch(intent))
    },
  }
  const found = (source: ChatRow[]) =>
    applyFacets(source, facets, facetSelection).filter((r) =>
      matchesAllTerms(chatSearchText(r), term),
    )
  const chosen = found(rows).filter((r) => selected.has(r.id))
  const elsewhere =
    view === 'all' || term.trim() === '' ? 0 : found(all).length - found(rows).length
  const shownViews = VIEWS.filter(
    (v) => (v.id !== 'pinned' && v.id !== 'shared') || counts[v.id] > 0 || v.id === view,
  )

  const refresh = () => queryClient.invalidateQueries({ queryKey: QUERY_KEY })

  const run = async (
    targets: ChatRow[],
    label: string,
    action: (row: ChatRow) => Promise<unknown>,
  ): Promise<ChatRow[]> => {
    if (targets.length === 0) return []
    setBusy(true)
    const results = await Promise.allSettled(targets.map(action))
    setBusy(false)
    void refresh()
    const failed = targets.filter((_, i) => results[i]?.status === 'rejected')
    const failures = failed.length
    if (failures === 0) return failed
    const n = targets.length
    toast(
      n === 1
        ? `That conversation could not be ${label}.`
        : failures === n
          ? `None of the ${n} conversations could be ${label}.`
          : `${failures} of ${n} ${noun(n)} could not be ${label}. The rest were.`,
      'error',
    )
    return failed
  }

  const archive = async (targets: ChatRow[]) => {
    const failed = await run(targets, 'archived', (r) => client.setArchived(r.id, true))
    if (failed.length > 0) return
    toast(
      targets.length === 1
        ? `Archived “${targets[0]?.title ?? ''}”`
        : `Archived ${targets.length} conversations`,
      'success',
      {
        action: {
          label: 'Undo',
          onClick: () => void run(targets, 'restored', (r) => client.setArchived(r.id, false)),
        },
      },
    )
  }

  const handlers = {
    pin: (row: ChatRow, pinned: boolean) =>
      void run([row], pinned ? 'pinned' : 'unpinned', (r) => client.setPinned(r.id, pinned)),
    rename: (row: ChatRow) => {
      setRenameValue(row.title)
      setRenaming(row)
    },
    archive: (row: ChatRow) => void archive([row]),
    restore: (row: ChatRow) => void run([row], 'restored', (r) => client.setArchived(r.id, false)),
    remove: (row: ChatRow) => setDeleting([row]),
  }

  const confirmRename = async () => {
    const row = renaming
    const title = renameValue.trim()
    if (!row) return
    if (title === '' || title === row.title) {
      setRenaming(null)
      return
    }
    const failed = await run([row], 'renamed', (r) => client.rename(r.id, title))
    if (failed.length === 0) setRenaming(null)
  }

  const confirmDelete = async () => {
    const targets = deleting
    const failed = await run(targets, 'deleted', (r) => client.remove(r.id))
    const gone = new Set(targets.filter((t) => !failed.includes(t)).map((t) => t.id))
    setSelected((prev) => new Set([...prev].filter((id) => !gone.has(id))))
    setDeleting([])
  }

  const ordering = search.sort ?? 'recent'
  const showAgent = (list?.agent_options.length ?? 0) > 1
  const selection = {
    selected,
    onChange: setSelected,
    label: (r: ChatRow) => `Select ${r.title}`,
    selectable: (r: ChatRow) => r.owned,
  }
  const menu = (r: ChatRow) => (r.owned ? rowMenuItems(r, handlers) : [])
  const menuLabel = (r: ChatRow) => `Actions for ${r.title}`
  const messages = {
    loading: 'Loading…',
    empty:
      all.length === 0
        ? {
            title: 'No conversations yet',
            message:
              'Start one and it lands here, with the agent that ran it, when you last touched it, and everything you said in it, searchable.',
          }
        : (VIEWS.find((v) => v.id === view)?.empty ?? ''),
    nothingFoundExtra:
      elsewhere > 0 ? (
        <SearchAllButton count={elsewhere} onClick={() => setSearch({ view: 'all' })} />
      ) : undefined,
    failed: overview.error ? 'Failed to load: ' + overview.error.message : undefined,
  }
  const emptyAction = all.length === 0 ? {} : { emptyAction: null }

  const pinnable = chosen.filter((r) => !r.pinned && !r.archived)
  const unpinnable = chosen.filter((r) => r.pinned)
  const archivable = chosen.filter((r) => !r.archived)
  const restorable = chosen.filter((r) => r.archived)

  return (
    <IndexPage
      header={{ title: 'Chats', subtitle: SUBJECT }}
      views={
        <ViewTabs
          views={shownViews.map((v) => ({
            id: v.id,
            label: v.label,
            href: v.id === 'active' ? '/chats' : `/chats?view=${v.id}`,
            count: list ? counts[v.id] : undefined,
          }))}
          activeId={view}
          onSelect={(id) => {
            setSelected(new Set())
            setSearch({ view: id === 'active' ? undefined : (id as ChatsSearch['view']) })
          }}
        />
      }
      ask={ask}
      search={{
        label: 'Search chats',
        placeholder: 'Ask or search, e.g. pinned chats with the catalog guide this week',
        value: term,
        onChange: (q) => setSearch({ q }),
        searchText: chatSearchText,
      }}
      facets={
        facets.length > 0
          ? {
              label: 'Filter chats',
              list: facets,
              selection: facetSelection,
              onChange: (next) =>
                setSearch({
                  agent: next.agent?.join(',') || undefined,
                  source: next.surface?.join(',') || undefined,
                  active: next.active?.join(',') || undefined,
                }),
              counts: true,
            }
          : undefined
      }
      display={{
        layout: {
          value: layout,
          options: LAYOUTS,
          onChange: (next) => {
            setLayout(next)
            writeLayout(next)
          },
        },
        ordering: {
          items: showAgent ? ORDERINGS : ORDERINGS.filter((o) => o.id !== 'agent'),
          value: ordering,
          onChange: (sort) => setSearch({ sort }),
        },
      }}
      primaryAction={{ label: 'New chat', href: '/chat' }}
      query={{
        data: list ? rows : undefined,
        narrowed: term.trim() !== '',
        isPending: overview.isPending,
        isError: overview.isError,
        error: overview.error,
      }}
      body={
        layout === 'list'
          ? {
              results: (shown: ChatRow[]) => (
                <ConversationList
                  label="Conversations"
                  groups={chatGroups(shown, ordering, view, now)}
                  rowKey={(r) => r.id}
                  content={(r, group) => chatListContent(r, group, view, now)}
                  selection={selection}
                  menu={menu}
                  menuLabel={menuLabel}
                />
              ),
              ...emptyAction,
              messages,
            }
          : {
              columns: chatColumns(now, view, showAgent),
              rowKey: (r: ChatRow) => r.id,
              onRowActivate: (r: ChatRow) => window.location.assign(r.href),
              rowActions: { menu, label: menuLabel },
              selection,
              ...emptyAction,
              messages,
            }
      }
    >
      {chosen.length > 0 ? (
        <BulkBar
          count={chosen.length}
          label="Actions for selected chats"
          busy={busy}
          onClear={() => setSelected(new Set())}
          actions={[
            ...(pinnable.length > 0
              ? [
                  {
                    label: 'Pin',
                    onClick: () =>
                      void run(pinnable, 'pinned', (r) => client.setPinned(r.id, true)),
                  },
                ]
              : []),
            ...(unpinnable.length > 0
              ? [
                  {
                    label: 'Unpin',
                    onClick: () =>
                      void run(unpinnable, 'unpinned', (r) => client.setPinned(r.id, false)),
                  },
                ]
              : []),
            ...(archivable.length > 0
              ? [{ label: 'Archive', onClick: () => void archive(archivable) }]
              : []),
            ...(restorable.length > 0
              ? [
                  {
                    label: 'Restore',
                    onClick: () =>
                      void run(restorable, 'restored', (r) => client.setArchived(r.id, false)),
                  },
                ]
              : []),
            { label: 'Delete', tone: 'danger' as const, onClick: () => setDeleting(chosen) },
          ]}
        />
      ) : null}
      <ConfirmAction
        open={renaming !== null}
        title="Rename conversation"
        body="This is the name shown everywhere this chat is listed."
        confirmLabel="Rename"
        busyLabel="Renaming…"
        busy={busy}
        tone="primary"
        initialFocusId="chat-rename"
        onCancel={() => setRenaming(null)}
        onConfirm={() => void confirmRename()}
      >
        <RenameField value={renameValue} onChange={setRenameValue} />
      </ConfirmAction>
      <ConfirmAction
        open={deleting.length > 0}
        title={
          deleting.length === 1
            ? 'Delete this conversation?'
            : `Delete ${deleting.length} conversations?`
        }
        body={
          deleting.length === 1
            ? `“${deleting[0]?.title ?? ''}” and every message in it will be permanently deleted. Archive it instead to keep it and take it out of your list.`
            : `${deleting.length} conversations and every message in them will be permanently deleted. Archive them instead to keep them and take them out of your list.`
        }
        confirmLabel={deleting.length === 1 ? 'Delete' : `Delete ${deleting.length}`}
        busyLabel="Deleting…"
        busy={busy}
        tone="danger"
        onCancel={() => setDeleting([])}
        onConfirm={() => void confirmDelete()}
      />
    </IndexPage>
  )
}
