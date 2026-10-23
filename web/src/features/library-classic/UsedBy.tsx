import { useState } from 'react'
import { ResourceChip } from '../../patterns'
import type { AgentRef } from './types'

const SHOWN = 3
const NONE = 'No agent uses it yet'

export const usedByText = (agents: readonly AgentRef[]) =>
  agents.map((agent) => agent.name).join(', ') || NONE

export const agentHref = (id: string) => `/agents?open=${encodeURIComponent(id)}`

export function UsedBy({ agents }: { agents: readonly AgentRef[] }) {
  const [open, setOpen] = useState(false)
  if (agents.length === 0) return <span className="tw:text-muted-foreground">{NONE}</span>
  const shown = open ? agents : agents.slice(0, SHOWN)
  const more = agents.length - shown.length
  return (
    <span className="tw:flex tw:flex-wrap tw:gap-1.5" role="list" aria-label="Agents that use it">
      {shown.map((agent) => (
        <span role="listitem" key={agent.id}>
          <ResourceChip
            kind="agent"
            size="sm"
            name={agent.name}
            avatarSeed={agent.id}
            href={agentHref(agent.id)}
          />
        </span>
      ))}
      {more > 0 || open ? (
        <span role="listitem">
          <ResourceChip.More
            size="sm"
            count={more}
            expanded={open}
            onClick={() => setOpen((value) => !value)}
          />
        </span>
      ) : null}
    </span>
  )
}
