import { createFileRoute } from '@tanstack/react-router'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from '../../patterns/toast'
import { ConfirmAction, IndexPage, SidePanel } from '../../patterns'
import { adminChatApi } from '../../features/admin-chat/api'
import { CHAT_SESSION_COLUMNS, chatSessionRowActions } from '../../features/admin-chat/columns'
import { SessionTail } from '../../features/admin-chat/SessionTail'
import type { ChatSession } from '../../features/admin-chat/types'
import { humanError } from '../../api/errorMessages'
import { useUrlSearchTerm } from '../../patterns/listState'

const QUERY_KEY = ['admin-chat-sessions'] as const
const REFRESH_MS = 5000

export const Route = createFileRoute('/admin/chat')({
  component: AdminChatRoute,
})

function AdminChatRoute() {
  const { api } = Route.useRouteContext()
  const client = useMemo(() => adminChatApi(api), [api])
  const queryClient = useQueryClient()
  const [killing, setKilling] = useState<ChatSession | null>(null)
  const [tailing, setTailing] = useState<ChatSession | null>(null)
  const { term, setTerm } = useUrlSearchTerm()

  const sessions = useQuery({
    queryKey: QUERY_KEY,
    queryFn: client.list,
    refetchInterval: REFRESH_MS,
  })

  useEffect(() => {
    if (sessions.error)
      toast('Failed to load chat sessions: ' + humanError(sessions.error), 'error')
  }, [sessions.error])

  const kill = useMutation({
    meta: { success: 'Session killed.' },
    mutationFn: (id: string) => client.kill(id),
    onSuccess: (_result, id) => {
      setKilling((current) => (current?.id === id ? null : current))
      return queryClient.invalidateQueries({ queryKey: QUERY_KEY })
    },
    onError: (e: Error) => toast('Kill failed: ' + humanError(e), 'error'),
  })

  const closeConfirm = useCallback(() => setKilling(null), [])
  const reportTailError = useCallback((message: string) => toast(message, 'error'), [])

  return (
    <IndexPage
      header={{
        eyebrow: 'Activity center',
        title: 'Chat runners',
        subtitle:
          'Live chat sessions and their sandbox runners — tail a run.log or kill a stuck session. For collected transcripts see Analyst sessions.',
      }}
      query={{
        data: sessions.data,
        isPending: sessions.isPending,
        isError: sessions.isError,
        error: sessions.error,
      }}
      search={{
        label: 'Search chat sessions',
        placeholder: 'Search by user, session or state…',
        value: term,
        onChange: setTerm,
        searchText: (s: ChatSession) => [s.user_email, s.id, s.state],
      }}
      body={{
        columns: CHAT_SESSION_COLUMNS,
        rowKey: (s) => s.id,
        rowActions: (s) => chatSessionRowActions(s, setTailing, setKilling),
        pinnedActions: true,
        messages: {
          loading: 'Loading chat sessions…',
          empty: 'No active chat sessions.',
          failed: sessions.error ? 'Failed to load: ' + sessions.error.message : undefined,
        },
      }}
    >
      <ConfirmAction
        open={killing !== null}
        title="Kill session?"
        body={killing ? `Session ${killing.id} will be terminated.` : undefined}
        confirmLabel="Kill session"
        busy={kill.isPending}
        onCancel={closeConfirm}
        onConfirm={() => killing && kill.mutate(killing.id)}
      />
      <SidePanel
        open={tailing !== null}
        onOpenChange={(open) => {
          if (!open) setTailing(null)
        }}
        title="Session tail"
        subtitle={tailing ? `${tailing.id} · ${tailing.user_email}` : undefined}
      >
        {tailing && (
          <SessionTail
            key={tailing.id}
            chatId={tailing.id}
            client={client}
            onError={reportTailError}
          />
        )}
      </SidePanel>
    </IndexPage>
  )
}
