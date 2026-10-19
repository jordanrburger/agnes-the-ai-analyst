import { Button } from '@keboola/design'
import { ChevronLeftIcon } from '@keboola/design/icons'
import { ActorHeader } from '../../patterns/ActorHeader'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { Note, type NoteAction, type NoteProps } from '../../patterns/Note'
import { STATUS_WORDS } from '../../patterns/statusWords'
import { agentDisplayName, type AgentIndexRow } from './model'

export const MANAGE_IN_ADMIN = { label: 'Manage in Admin', href: '/admin/agents' } as const

export function ownerLeftText(agent: AgentIndexRow, isAdmin: boolean): string {
  return `${agent.ownership.owner_name ?? 'Its owner'} no longer has access, so it can't run or chat. ${isAdmin ? 'Hand it to someone else in Admin.' : 'Ask an admin to hand it over.'}`
}

export function ownerLeftNote(
  agent: AgentIndexRow,
  isAdmin: boolean,
  copy?: { onDuplicate: () => void; busy: boolean },
): NoteProps {
  const actions: NoteAction[] = [
    ...(isAdmin ? [{ ...MANAGE_IN_ADMIN }] : []),
    ...(copy
      ? [
          {
            label: copy.busy ? 'Duplicating…' : 'Duplicate',
            onClick: () => {
              if (!copy.busy) copy.onDuplicate()
            },
          },
        ]
      : []),
  ]
  return {
    tone: 'neutral',
    heading: 'Its owner left',
    children: ownerLeftText(agent, isAdmin),
    actions: actions.length > 0 ? actions : undefined,
  }
}

export function UnavailableAgentPane({
  agent,
  brand,
  isAdmin,
  fullScreen,
  onClose,
  onDuplicate,
  duplicating = false,
}: {
  agent: AgentIndexRow
  brand: string
  isAdmin: boolean
  fullScreen: boolean
  onClose: () => void
  onDuplicate?: () => void
  duplicating?: boolean
}) {
  return (
    <div className="agent-detail" data-pane="unavailable">
      {fullScreen ? (
        <div className="agent-detail__back">
          <Button variant="invisible" size="small" onClick={onClose}>
            <ChevronLeftIcon aria-hidden size={18} />
            Agents
          </Button>
        </div>
      ) : null}
      <div className="agent-detail__scroll">
        <div className="agent-detail__col">
          <ActorHeader
            face={<AgentAvatar seed={agent.id} kind="gone" size={56} state="idle" flat />}
            name={agentDisplayName(agent, brand)}
            status={{ tone: 'unavailable', label: STATUS_WORDS.unavailable }}
          />
          <div className="agent-detail__note">
            <Note
              {...ownerLeftNote(
                agent,
                isAdmin,
                onDuplicate ? { onDuplicate, busy: duplicating } : undefined,
              )}
            />
          </div>
        </div>
      </div>
    </div>
  )
}
