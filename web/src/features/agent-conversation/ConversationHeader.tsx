import { Button, DropdownMenu } from '@keboola/design'
import { CheckIcon, ChevronDownIcon, PanelRightIcon } from '@keboola/design/icons'
import { useQuery } from '@tanstack/react-query'
import { OverflowMenu, useNarrow, type OverflowMenuItem } from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import {
  agentDisplayName,
  agentStatus,
  builderHref,
  isRecipient,
  isUnpublished,
  type AgentIndexRow,
} from '../agents-list/model'
import type { ScheduleRow } from '../agent-schedules/types'
import { conversationApi } from './api'
import {
  historyLabel,
  openLive,
  openSession,
  statusLine,
  type ConversationDetail,
  type ConversationListItem,
} from './model'

export const HISTORY_KEY = 'agent-conversations'

function History({ detail, items }: { detail: ConversationDetail; items: ConversationListItem[] }) {
  const current = detail.sessionId
  return (
    <DropdownMenu>
      <DropdownMenu.Trigger asChild>
        <Button type="button" variant="invisible" size="small">
          History
          <ChevronDownIcon aria-hidden size={16} />
        </Button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Content align="end">
        {items.map((item) => (
          <DropdownMenu.Item key={item.id} onSelect={() => pickConversation(detail, item)}>
            <span className="agent-conv-menu__row">
              {historyLabel(item)}
              {item.id === current ? <CheckIcon aria-hidden size={14} /> : null}
            </span>
          </DropdownMenu.Item>
        ))}
      </DropdownMenu.Content>
    </DropdownMenu>
  )
}

function pickConversation(detail: ConversationDetail, item: ConversationListItem) {
  if (item.live) openLive(detail.agentId)
  else openSession(item.id, detail.agentId, item.archived)
}

export function ConversationHeader({
  agent,
  brand,
  schedules,
  detail,
  panelOpen,
  onShare,
  onSaveTemplate,
  onDuplicate,
  onDelete,
  onTogglePanel,
}: {
  agent: AgentIndexRow
  brand: string
  schedules: ScheduleRow[]
  detail: ConversationDetail
  panelOpen: boolean
  onShare: () => void
  onSaveTemplate: () => void
  onDuplicate: () => void
  onDelete: () => void
  onTogglePanel?: () => void
}) {
  const recipient = isRecipient(agent)
  const owner = !recipient && agent.mine && agent.ownership.kind === 'mine'
  const phone = useNarrow()
  const list = useQuery({
    queryKey: [HISTORY_KEY, detail.agentId],
    queryFn: () => conversationApi.list(detail.agentId),
    retry: false,
  })
  const conversations: ConversationListItem[] = list.data?.items ?? []
  const hasHistory = conversations.length > 1

  const named = !agent.is_default
  const items: OverflowMenuItem[] = [
    ...(owner && named && agent.editable
      ? [{ label: 'Edit agent', href: builderHref(agent) }]
      : []),
    ...(owner && named ? [{ label: 'Save as template…', onSelect: onSaveTemplate }] : []),
    ...(named ? [{ label: 'Duplicate', onSelect: onDuplicate }] : []),
    ...(phone && hasHistory
      ? conversations
          .filter((item) => item.id !== detail.sessionId)
          .map((item) => ({
            label: `History: ${historyLabel(item)}`,
            onSelect: () => pickConversation(detail, item),
          }))
      : []),
    ...(owner && named && agent.deletable
      ? [{ label: 'Delete…', danger: true, onSelect: onDelete }]
      : []),
  ]

  const name = agentDisplayName(agent, brand)
  const line = statusLine(agent, schedules, new Date(), phone)
  return (
    <div className="agent-conv-header" data-tone={agentStatus(agent).tone}>
      <AgentAvatar
        seed={agent.id}
        kind={agent.is_default ? 'default' : 'named'}
        size={32}
        state={agentStatus(agent).avatar}
        flat={isUnpublished(agent)}
        outline={isUnpublished(agent)}
      />
      <div className="agent-conv-header__who">
        <h2 className="agent-conv-header__name">{name}</h2>
        {line ? <p className="agent-conv-header__line">{line}</p> : null}
      </div>
      {detail.readOnly ? (
        <span className="agent-conv-header__earlier">Earlier conversation</span>
      ) : null}
      <div className="agent-conv-header__actions">
        {hasHistory && !phone ? <History detail={detail} items={conversations} /> : null}
        {owner && named ? (
          <Button type="button" variant="secondary" size="small" onClick={onShare}>
            Share…
          </Button>
        ) : null}
        <OverflowMenu label="More actions" items={items} variant="invisible" />
        {onTogglePanel ? (
          <Button
            type="button"
            variant="invisible"
            size="icon"
            aria-label={panelOpen ? 'Hide agent panel' : 'Show agent panel'}
            aria-pressed={panelOpen}
            data-panel-toggle=""
            onClick={onTogglePanel}
          >
            <PanelRightIcon aria-hidden size={16} />
          </Button>
        ) : null}
      </div>
    </div>
  )
}
