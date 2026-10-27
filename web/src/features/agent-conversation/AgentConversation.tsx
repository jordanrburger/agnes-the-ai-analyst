import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import { createPortal } from 'react-dom'
import type { ApiClient } from '../../api/client'
import { agentSchedulesApi } from '../agent-schedules/api'
import { agentsListApi } from '../agents-list/api'
import { copyMadeWords } from '../agents-list/model'
import { SaveTemplateDialog, saveTemplateProblem } from '../agents-list/SaveTemplateDialog'
import { useAgentLook } from '../agents-list/AgentLookDialog'
import { ConfirmAction } from '../../patterns'
import { flashToast, toast } from '../../patterns/toast'
import { ShareDialog } from '../share-dialog/ShareDialog'
import { ConversationHeader } from './ConversationHeader'
import type { AgentIndexRow } from '../agents-list/model'
import type { ScheduleRow } from '../agent-schedules/types'
import {
  AGENT_CONTEXT_MESSAGE,
  asConversationDetail,
  CONVERSATION_EVENT,
  DELETE_MESSAGE,
  DUPLICATE_MESSAGE,
  HEADER_SHOWN_MESSAGE,
  LIST_SHOWN_MESSAGE,
  PANEL_FOCUS_MESSAGE,
  PANEL_MESSAGE,
  PANEL_READY_MESSAGE,
  PANEL_STATE_MESSAGE,
  SAVE_TEMPLATE_MESSAGE,
  LOOK_MESSAGE,
  SESSION_MESSAGE,
  SHARE_MESSAGE,
  tellParent,
  type ConversationDetail,
  type TopicItem,
} from './model'

const INDEX_KEY = ['agents-index'] as const
const SCHEDULES_KEY = ['agent-schedules'] as const
const CONTEXT_OVERDUE_MS = 4500

function useSlot(id: string, active: boolean): HTMLElement | null {
  const [slot, setSlot] = useState<HTMLElement | null>(null)
  useEffect(() => {
    const el = active ? document.getElementById(id) : null
    el?.classList.add('tailwindcss-preflight')
    setSlot(el)
  }, [id, active])
  return slot
}

export function AgentConversation({ api, brand = 'Agnes' }: { api: ApiClient; brand?: string }) {
  const queryClient = useQueryClient()
  const [detail, setDetail] = useState<ConversationDetail | null>(null)
  const [panelOpen, setPanelOpen] = useState(false)
  const [listShown, setListShown] = useState(false)
  const [sharing, setSharing] = useState(false)
  const [templating, setTemplating] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [parentContext, setParentContext] = useState<{
    agent: AgentIndexRow
    schedules: ScheduleRow[]
    topicsManaged: boolean
    topics: TopicItem[] | null | undefined
  } | null>(null)
  const embedded = document.documentElement.dataset.embedded === 'pane' && window.parent !== window
  const [contextOverdue, setContextOverdue] = useState(false)
  const client = useMemo(() => agentsListApi(api), [api])
  const scheduleClient = useMemo(() => agentSchedulesApi(api), [api])
  const { openLook, lookDialog } = useAgentLook(client, brand)

  useEffect(() => {
    const onEvent = (e: Event) => setDetail(asConversationDetail((e as CustomEvent).detail))
    window.addEventListener(CONVERSATION_EVENT, onEvent)
    return () => window.removeEventListener(CONVERSATION_EVENT, onEvent)
  }, [])

  useEffect(() => {
    const onMessage = (event: MessageEvent) => {
      if (event.origin !== window.location.origin || event.source !== window.parent) return
      const data: unknown = event.data
      if (!data || typeof data !== 'object') return
      const message = data as {
        type?: unknown
        open?: unknown
        shown?: unknown
        agent?: AgentIndexRow
        schedules?: ScheduleRow[]
        topicsManaged?: boolean
        topics?: TopicItem[] | null
      }
      if (message.type === AGENT_CONTEXT_MESSAGE) {
        if (message.agent && typeof message.agent.id === 'string')
          setParentContext({
            agent: message.agent,
            schedules: message.schedules ?? [],
            topicsManaged: message.topicsManaged === true,
            topics: message.topics,
          })
      } else if (message.type === PANEL_STATE_MESSAGE) setPanelOpen(message.open === true)
      else if (message.type === LIST_SHOWN_MESSAGE) setListShown(message.shown === true)
      else if (message.type === PANEL_FOCUS_MESSAGE)
        document.querySelector<HTMLElement>('[data-panel-toggle]')?.focus()
    }
    window.addEventListener('message', onMessage)
    tellParent({ type: PANEL_READY_MESSAGE })
    return () => window.removeEventListener('message', onMessage)
  }, [])

  const reportedAgent = detail?.agentId
  const reportedSession = detail?.sessionId ?? null
  const reportedPinned = Boolean(
    detail &&
    (detail.topic !== null || (detail.sessionId && detail.sessionId !== detail.liveSessionId)),
  )
  useEffect(() => {
    if (reportedAgent)
      tellParent({
        type: SESSION_MESSAGE,
        agentId: reportedAgent,
        sessionId: reportedSession,
        pinned: reportedPinned,
      })
  }, [reportedAgent, reportedSession, reportedPinned])

  const headerSlot = useSlot('agent-conv-header', detail !== null)

  const index = useQuery({
    queryKey: INDEX_KEY,
    queryFn: client.index,
    enabled: detail !== null && (!embedded || contextOverdue),
  })
  const schedulesQuery = useQuery({
    queryKey: SCHEDULES_KEY,
    queryFn: scheduleClient.list,
    enabled: detail !== null && (!embedded || contextOverdue),
    retry: false,
  })

  const forwarded = parentContext?.agent.id === detail?.agentId ? parentContext : null
  const waitingForContext = embedded && detail !== null && forwarded === null
  useEffect(() => {
    setContextOverdue(false)
    if (!waitingForContext) return
    const timer = window.setTimeout(() => setContextOverdue(true), CONTEXT_OVERDUE_MS)
    return () => window.clearTimeout(timer)
  }, [waitingForContext, detail?.agentId])
  const agent = detail
    ? (forwarded?.agent ?? index.data?.agents.find((a) => a.id === detail.agentId) ?? null)
    : null
  const saveTemplate = useMutation({
    mutationFn: (draft: { name: string; description: string }) =>
      client.saveTemplate(agent?.id ?? '', draft),
    onSuccess: async (template) => {
      setTemplating(false)
      await queryClient.invalidateQueries({ queryKey: ['agent-templates'] })
      toast('Saved as a template. Only you can use it until you share it.', 'success', {
        action: {
          label: 'Open template',
          onClick: () =>
            window.location.assign(`/agents?view=templates&tpl=${encodeURIComponent(template.id)}`),
        },
      })
    },
  })
  const duplicate = useMutation({
    mutationFn: (agentId: string) => client.duplicate(agentId),
    onSuccess: (copy) => {
      flashToast(copyMadeWords(copy).text)
      window.location.assign(`/chat?agent=${encodeURIComponent(copy.slug)}`)
    },
    onError: (e: Error) => toast('Could not duplicate the agent: ' + e.message, 'error'),
  })
  const remove = useMutation({
    mutationFn: (target: { id: string; name: string }) => client.remove(target.id),
    onSuccess: (_, target) => {
      flashToast(`Deleted “${target.name}”.`)
      window.location.assign('/agents')
    },
    onError: (e: Error) => toast('Could not delete the agent: ' + e.message, 'error'),
  })
  useEffect(() => {
    window.dispatchEvent(new CustomEvent('agnes:agent-conversation-ready'))
  }, [])
  const shownAgent = headerSlot && agent ? agent.id : null
  useEffect(() => {
    if (shownAgent) tellParent({ type: HEADER_SHOWN_MESSAGE, agentId: shownAgent })
  }, [shownAgent])
  if (!detail || !agent) return null
  const schedules =
    forwarded?.schedules ?? (schedulesQuery.data?.data ?? []).filter((s) => s.agent_id === agent.id)
  const isAdmin = index.data?.is_admin ?? false
  const changed = () => {
    void queryClient.invalidateQueries({ queryKey: SCHEDULES_KEY })
    void queryClient.invalidateQueries({ queryKey: INDEX_KEY })
  }

  return (
    <>
      {headerSlot
        ? createPortal(
            <ConversationHeader
              agent={agent}
              brand={brand}
              schedules={schedules}
              detail={detail}
              parentTopics={forwarded?.topicsManaged ? { items: forwarded.topics } : undefined}
              listShown={embedded && listShown}
              panelOpen={panelOpen}
              onShare={() => {
                if (embedded) tellParent({ type: SHARE_MESSAGE, agentId: agent.id })
                else setSharing(true)
              }}
              onSaveTemplate={() => {
                if (embedded) {
                  tellParent({ type: SAVE_TEMPLATE_MESSAGE, agentId: agent.id })
                  return
                }
                saveTemplate.reset()
                setTemplating(true)
              }}
              onDuplicate={() => {
                if (embedded) tellParent({ type: DUPLICATE_MESSAGE, agentId: agent.id })
                else duplicate.mutate(agent.id)
              }}
              onDelete={() => {
                if (embedded) tellParent({ type: DELETE_MESSAGE, agentId: agent.id })
                else setDeleting(true)
              }}
              onTogglePanel={
                !embedded ? undefined : () => tellParent({ type: PANEL_MESSAGE, open: 'toggle' })
              }
              onChangeLook={() => {
                if (embedded) {
                  if (document.activeElement instanceof HTMLElement) document.activeElement.blur()
                  window.parent.focus()
                  tellParent({ type: LOOK_MESSAGE, agentId: agent.id })
                } else openLook(agent)
              }}
            />,
            headerSlot,
          )
        : null}
      {!embedded ? (
        <ConfirmAction
          open={deleting}
          title={`Delete “${agent.name}”?`}
          body="Its schedules stop and the people it is shared with lose access. Past chats stay in your history. This can't be undone."
          confirmLabel="Delete"
          busyLabel="Deleting…"
          busy={remove.isPending}
          tone="danger"
          onCancel={() => setDeleting(false)}
          onConfirm={() => remove.mutate({ id: agent.id, name: agent.name })}
        />
      ) : null}
      {!embedded ? lookDialog : null}
      {!embedded ? (
        <SaveTemplateDialog
          open={templating}
          agentName={agent.name}
          agentRole={agent.role ?? ''}
          editHref={`/agents/build?open=${encodeURIComponent(agent.id)}`}
          busy={saveTemplate.isPending}
          problem={saveTemplate.error ? saveTemplateProblem(saveTemplate.error) : null}
          onCancel={() => setTemplating(false)}
          onSave={(draft) => saveTemplate.mutate(draft)}
        />
      ) : null}
      {sharing ? (
        <ShareDialog
          api={api}
          request={{
            resourceType: 'agent',
            resourceId: agent.id,
            title: agent.name,
            approvalRequired: agent.sharing?.approval_required ?? true,
            draft: agent.status !== 'ready',
            isAdmin,
          }}
          onClose={() => setSharing(false)}
          onSaved={() => {
            changed()
            setSharing(false)
          }}
          onDeclinesSeen={changed}
          onMarkedReady={changed}
        />
      ) : null}
    </>
  )
}
