import { useInfiniteQuery } from '@tanstack/react-query'
import { createFileRoute, Link } from '@tanstack/react-router'
import { useEffect, useMemo } from 'react'
import { chatApi, type AdminChangeView } from '../../features/chat/api'
import { IndexPage, StatusMark, Timestamp, type Column } from '../../patterns'
import { useUrlSearchTerm } from '../../patterns/listState'
import { SETTLED_TONES, type StatusTone } from '../../patterns/statusWords'

const PAGE_SIZE = 50

const STATE: Readonly<Record<string, { tone: StatusTone; label: string }>> = {
  pending: { tone: 'needs-you', label: 'Waiting for you' },
  approved: { tone: 'running', label: 'Running' },
  executed: { tone: 'ready', label: 'Ran' },
  failed: { tone: 'failed', label: 'Did not complete' },
  declined: { tone: 'stopped', label: 'Not run' },
  expired: { tone: 'stopped', label: 'Expired' },
}

const POLICY: Readonly<Record<string, string>> = {
  allow: 'Ran at once',
  ask: 'Asked you',
}

const text = (value: unknown): string => (typeof value === 'string' ? value : '')

const stateLabel = (row: AdminChangeView): string | undefined => {
  const status = row.result_status ?? 0
  if (row.state === 'executed' && status >= 400) return `Ran, the server answered ${status}`
  return STATE[row.state]?.label
}

const searchText = (row: AdminChangeView): string =>
  [
    text(row.preview?.category_label),
    row.category,
    text(row.preview?.summary),
    POLICY[row.policy ?? ''],
    stateLabel(row),
  ]
    .filter(Boolean)
    .join(' ')

const columns: Column<AdminChangeView>[] = [
  {
    id: 'when',
    header: 'Time',
    cell: (row) => <Timestamp value={row.created_at ?? null} />,
  },
  {
    id: 'category',
    header: 'Category',
    cell: (row) => text(row.preview?.category_label) || row.category || '',
  },
  { id: 'policy', header: 'Policy', cell: (row) => POLICY[row.policy ?? ''] ?? row.policy ?? '' },
  {
    id: 'state',
    header: 'State',
    cell: (row) => {
      const known = STATE[row.state]
      if (!known) return row.state
      const label = stateLabel(row) ?? known.label
      return SETTLED_TONES.has(known.tone) ? (
        label
      ) : (
        <StatusMark tone={known.tone} label={label} quiet />
      )
    },
  },
  { id: 'summary', header: 'Change', cell: (row) => text(row.preview?.summary) },
  {
    id: 'conversation',
    header: 'Conversation',
    cell: (row) =>
      row.chat_session_id ? (
        <Link to="/chat" search={{ session: row.chat_session_id }}>
          Open the chat
        </Link>
      ) : null,
  },
]

export const Route = createFileRoute('/me/admin-changes')({
  component: MyAdminChangesRoute,
})

function MyAdminChangesRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => chatApi(api), [api])
  const { term, setTerm } = useUrlSearchTerm()
  const query = useInfiniteQuery({
    queryKey: ['me-admin-changes'],
    queryFn: ({ pageParam }) => client.myAdminChanges(pageParam),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) =>
      last.length >= PAGE_SIZE ? (last[last.length - 1]?.created_at ?? undefined) : undefined,
  })

  useEffect(() => {
    document.title = `Admin changes by your chats — ${bootstrap.instance.name}`
  }, [bootstrap.instance.name])

  const rows = query.data?.pages.flat()

  return (
    <IndexPage
      header={{
        eyebrow: 'Account',
        title: 'Admin changes by your chats',
        subtitle:
          'Changes your chats made with your admin rights, and the ones that waited for your decision.',
      }}
      query={{
        data: rows,
        isPending: query.isPending,
        isError: query.isError,
        error: query.error,
        more: query.hasNextPage
          ? {
              busy: query.isFetchingNextPage,
              error: query.isFetchNextPageError,
              onLoad: () => void query.fetchNextPage(),
            }
          : undefined,
      }}
      search={{
        label: 'Search admin changes',
        placeholder: 'Search by category or change',
        value: term,
        onChange: setTerm,
        searchText,
      }}
      body={{
        columns,
        rowKey: (row: AdminChangeView) => row.request_id,
        messages: {
          loading: 'Loading…',
          empty: <p>No chat has made an admin change with your rights yet.</p>,
          failed: 'Failed to load the admin changes.',
        },
      }}
    />
  )
}
