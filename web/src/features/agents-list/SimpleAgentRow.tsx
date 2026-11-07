import { TextInput } from '@keboola/design'
import { useRef, useState, type KeyboardEvent } from 'react'
import { OverflowMenu, type OverflowMenuItem } from '../../patterns'
import { StatusMark } from '../../patterns/StatusMark'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { AgentRow } from './AgentRow'
import { needsYouMark } from './activity'
import { agentDisplayName, type AgentIndexRow } from './model'

export interface SimpleAgentRowProps {
  agent: AgentIndexRow
  brand: string
  open: boolean
  focusable: boolean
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
  focusable,
  renaming,
  menu,
  onOpen,
  onRename,
  onRenameDone,
}: SimpleAgentRowProps) {
  if (renaming)
    return <RenameField agent={agent} brand={brand} onRename={onRename} onDone={onRenameDone} />
  const mark = needsYouMark(agent)
  return (
    <div className="agents-simple__item" data-open={open || undefined}>
      <AgentRow
        agent={agent}
        brand={brand}
        open={open}
        focusable={focusable}
        calm
        end={mark ? <StatusMark tone={mark.tone} label={mark.label} compact bare /> : null}
        onOpen={onOpen}
      />
      {menu.length > 0 ? (
        <span className="agents-simple__menu">
          <OverflowMenu
            label={`More for ${agentDisplayName(agent, brand)}`}
            items={menu}
            variant="invisible"
          />
        </span>
      ) : null}
    </div>
  )
}
