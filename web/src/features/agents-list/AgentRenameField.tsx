import { TextInput } from '@keboola/design'
import { useRef, useState, type KeyboardEvent } from 'react'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { agentDisplayName, type AgentIndexRow } from './model'

export function AgentRenameField({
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
