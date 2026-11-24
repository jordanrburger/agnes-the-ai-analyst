import { Fragment } from 'react'
import { AgentAvatar, type AgentAvatarState } from './AgentAvatar'
import { PersonAvatar } from './PersonAvatar'
import './AgentHandoffRoute.css'

export interface AgentHandoffRouteAgent {
  id: string
  name: string
  owner?: string | null
}

function RouteAgent({ agent, end }: { agent: AgentHandoffRouteAgent; end?: boolean }) {
  return (
    <span className="handoff-route__agent" data-end={end || undefined}>
      <AgentAvatar seed={agent.id} size={28} />
      <span className="handoff-route__who">
        <span className="handoff-route__name">{agent.name}</span>
        <span className="handoff-route__owner">
          {agent.owner ? (
            <>
              <PersonAvatar user={{ name: agent.owner }} size={14} />
              {`${agent.owner}’s`}
            </>
          ) : (
            'Yours'
          )}
        </span>
      </span>
    </span>
  )
}

export function AgentHandoffRoute({
  from,
  to,
  goal,
  note,
}: {
  from: AgentHandoffRouteAgent
  to: AgentHandoffRouteAgent
  goal?: string | null
  note?: string
}) {
  return (
    <div className="handoff-route">
      <div className="handoff-route__stage">
        <RouteAgent agent={from} />
        <span className="handoff-route__line">
          <span className="handoff-route__packet" aria-hidden />
          <span className="handoff-route__verb">hands work to</span>
        </span>
        <RouteAgent agent={to} end />
        {goal && <p className="handoff-route__goal">{goal}</p>}
      </div>
      {note && <p className="handoff-route__note">{note}</p>}
    </div>
  )
}

export function AgentTrail({
  agents,
  size = 18,
  lastState,
  decorative = false,
}: {
  agents: readonly { id: string; name: string }[]
  size?: number
  lastState?: AgentAvatarState
  decorative?: boolean
}) {
  return (
    <span
      className="agent-trail"
      role={decorative ? undefined : 'img'}
      aria-hidden={decorative || undefined}
      aria-label={decorative ? undefined : agents.map((a) => a.name).join(' to ')}
    >
      {agents.map((agent, index) => (
        <Fragment key={agent.id}>
          {index > 0 && <span className="agent-trail__arrow" />}
          <AgentAvatar
            seed={agent.id}
            size={size}
            state={index === agents.length - 1 ? lastState : undefined}
          />
        </Fragment>
      ))}
    </span>
  )
}
