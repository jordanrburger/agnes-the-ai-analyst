import { TextInput } from '@keboola/design'
import { useRef, useState, type KeyboardEvent, type MouseEvent } from 'react'
import { OverflowMenu, type OverflowMenuItem } from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { ListRow } from '../../patterns/ListRow'
import { StatusMark } from '../../patterns/StatusMark'
import { agentListHref } from './AgentRow'
import { needsYouMark } from './activity'
import { agentDisplayName, agentStatus, faceState, type AgentIndexRow } from './model'

const plainClick = (e: MouseEvent) =>
  !(e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0)

export interface SimpleAgentRowProps {
  agent: AgentIndexRow
  brand: string
  open: boolean
  renaming: boolean
  menu: OverflowMenuItem[]
  onOpen: (agent: AgentIndexRow) => void
  onRename: (agent: AgentIndexRow, name: string) => void
  onRenameDone: () => void
}

function RenameField({
  agent,
  brand,
  onRename,
  onDone,
}: {
  agent: AgentIndexRow
  brand: string
  onRename: (agent: AgentIndexRow, name: string) => void
  onDone: () => void
}) {
  const [name, setName] = useState(agentDisplayName(agent, brand))
  const settled = useRef(false)
  const finish = () => {
    settled.current = true
    onDone()
  }
  const commit = () => {
    if (settled.current) return
    const next = name.trim()
    if (next && next !== agent.name) onRename(agent, next)
    finish()
  }
  const onKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'Enter') {
      e.preventDefault()
      commit()
    } else if (e.key === 'Escape') {
      e.preventDefault()
      finish()
    }
  }
  return (
    <div className="agents-simple__rename">
      <AgentAvatar seed={agent.id} size={28} look={agent.avatar} />
      <TextInput
        autoFocus
        aria-label={`Rename ${agentDisplayName(agent, brand)}`}
        value={name}
        maxLength={120}
        onValueChange={setName}
        onKeyDown={onKeyDown}
        onBlur={commit}
      />
    </div>
  )
}

export function SimpleAgentRow({
  agent,
  brand,
  open,
  renaming,
  menu,
  onOpen,
  onRename,
  onRenameDone,
}: SimpleAgentRowProps) {
  if (renaming)
    return <RenameField agent={agent} brand={brand} onRename={onRename} onDone={onRenameDone} />
  const name = agentDisplayName(agent, brand)
  const mark = needsYouMark(agent)
  return (
    <ListRow
      href={agentListHref(agent.id)}
      selected={open}
      data-agent-row={agent.id}
      clamp={1}
      mark={
        <AgentAvatar
          seed={agent.id}
          size={28}
          state={faceState(agentStatus(agent))}
          look={agent.avatar}
        />
      }
      title={name}
      trailing={mark ? <StatusMark tone={mark.tone} label={mark.label} compact /> : undefined}
      action={
        menu.length > 0 ? <OverflowMenu label={`More for ${name}`} items={menu} /> : undefined
      }
      actionReveal="hover"
      onClick={(e: MouseEvent<HTMLAnchorElement>) => {
        if (!plainClick(e)) return
        e.preventDefault()
        onOpen(agent)
      }}
    />
  )
}
