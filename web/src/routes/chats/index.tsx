import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useAppToast } from '../../components/Toaster'
import {
  BulkBar,
  ConfirmAction,
  IndexPage,
  matchesAllTerms,
  OverflowMenu,
  type FacetSelection,
} from '../../patterns'
import { chatsApi } from '../../features/chats/api'
import {
  chatFacets,
  inStatus,
  matchesFacets,
  chatSearchText,
  sortChats,
} from '../../features/chats/filter'
import { chatColumns, rowMenuItems } from '../../features/chats/parts'
import { ChatsToolbar, RenameField } from '../../features/chats/toolbar'
import type { ChatRow, ChatSort, ChatStatus } from '../../features/chats/types'

export const Route = createFileRoute('/chats/')({
  component: ChatsRoute,
})

const QUERY_KEY = ['chats', 'overview'] as const

const SUBJECT =
  'Every conversation you have had with your agents. Search it, pin what you keep coming back to, archive what you are done with.'

function noun(count: number): string {
  return count === 1 ? 'conversation' : 'conversations'
}

function ChatsRoute() {
  const { api } = Route.useRouteContext()
  const client = useMemo(() => chatsApi(api), [api])
  const queryClient = useQueryClient()
  const toast = useAppToast()

  const [term, setTerm] = useState('')
  const [status, setStatus] = useState<ChatStatus>('active')
  const [pinnedOnly, setPinnedOnly] = useState(false)
  const [sharedOnly, setSharedOnly] = useState(false)
  const [facetSelection, setFacetSelection] = useState<FacetSelection>({})
  const [sort, setSort] = useState<ChatSort>('updated_desc')
  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set())
  const [renaming, setRenaming] = useState<ChatRow | null>(null)
  const [renameValue, setRenameValue] = useState('')
  const [deleting, setDeleting] = useState<ChatRow[]>([])
  const [busy, setBusy] = useState(false)

  const overview = useQuery({ queryKey: QUERY_KEY, queryFn: client.overview })

  useEffect(() => {
    if (overview.error) toast('Failed to load: ' + overview.error.message, 'error')
  }, [overview.error, toast])

  const list = overview.data
  const all = useMemo(() => list?.rows ?? [], [list])
  const inView = useMemo(
    () =>
      all.filter(
        (r) =>
          (term.trim() !== '' || inStatus(r, status)) &&
          (!pinnedOnly || r.pinned) &&
          (!sharedOnly || r.shared),
      ),
    [all, term, status, pinnedOnly, sharedOnly],
  )
  const facets = useMemo(() => chatFacets(list), [list])
  const rows = useMemo(
    () =>
      sortChats(
        inView.filter((r) => matchesFacets(r, facets, facetSelection)),
        sort,
      ),
    [inView, facets, facetSelection, sort],
  )
  const now = useMemo(
    () => new Date(overview.dataUpdatedAt || Date.now()),
    [overview.dataUpdatedAt],
  )
  const chosen = rows.filter((r) => selected.has(r.id) && matchesAllTerms(chatSearchText(r), term))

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

  const pinnable = chosen.filter((r) => !r.pinned && !r.archived)
  const unpinnable = chosen.filter((r) => r.pinned)
  const archivable = chosen.filter((r) => !r.archived)
  const restorable = chosen.filter((r) => r.archived)
  const filtered = all.length > 0 && rows.length === 0

  return (
    <IndexPage
      header={{ title: 'Chats', subtitle: SUBJECT }}
      search={{
        label: 'Search chats',
        placeholder: 'Search chats…',
        value: term,
        onChange: setTerm,
        searchText: chatSearchText,
      }}
      filter={
        <ChatsToolbar
          list={list}
          rows={inView}
          facets={facets}
          status={status}
          onStatusChange={setStatus}
          pinnedOnly={pinnedOnly}
          onPinnedOnlyChange={setPinnedOnly}
          sharedOnly={sharedOnly}
          onSharedOnlyChange={setSharedOnly}
          selection={facetSelection}
          onSelectionChange={setFacetSelection}
          sort={sort}
          onSortChange={setSort}
        />
      }
      primaryAction={{ label: 'New chat', href: '/chat' }}
      query={{
        data: overview.data ? rows : undefined,
        isPending: overview.isPending,
        isError: overview.isError,
        error: overview.error,
      }}
      body={{
        columns: chatColumns(now),
        rowKey: (r: ChatRow) => r.id,
        onRowActivate: (r: ChatRow) => window.location.assign(r.href),
        rowActions: (r: ChatRow) =>
          r.owned ? (
            <OverflowMenu label={`Actions for ${r.title}`} items={rowMenuItems(r, handlers)} />
          ) : null,
        selection: {
          selected,
          onChange: setSelected,
          label: (r: ChatRow) => `Select ${r.title}`,
          selectable: (r: ChatRow) => r.owned,
        },
        messages: {
          loading: 'Loading…',
          empty: filtered ? (
            <>
              <p>Nothing matches these filters.</p>
              <p>Take a filter off above.</p>
            </>
          ) : (
            <>
              <p>No conversations yet</p>
              <p>
                Start one and it lands here — with the agent that ran it, when you last touched it,
                and everything you said in it, searchable.
              </p>
              <p>
                <a href="/chat">Start a chat</a>
              </p>
            </>
          ),
          nothingFound: 'Nothing matches this search. Try a shorter search term.',
          failed: overview.error ? 'Failed to load: ' + overview.error.message : undefined,
        },
      }}
    >
      {chosen.length > 0 ? (
        <BulkBar
          count={chosen.length}
          label="Actions for selected chats"
          busy={busy}
          onClear={() => setSelected(new Set())}
          actions={[
            {
              label: 'Pin',
              disabled: pinnable.length === 0,
              onClick: () => void run(pinnable, 'pinned', (r) => client.setPinned(r.id, true)),
            },
            {
              label: 'Unpin',
              disabled: unpinnable.length === 0,
              onClick: () => void run(unpinnable, 'unpinned', (r) => client.setPinned(r.id, false)),
            },
            {
              label: 'Archive',
              disabled: archivable.length === 0,
              onClick: () => void archive(archivable),
            },
            {
              label: 'Restore',
              disabled: restorable.length === 0,
              onClick: () =>
                void run(restorable, 'restored', (r) => client.setArchived(r.id, false)),
            },
            { label: 'Delete', tone: 'danger', onClick: () => setDeleting(chosen) },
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
