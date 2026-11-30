import { Button } from '@keboola/design'
import { useState, type MouseEvent } from 'react'
import { ListSearch, QUICK_FILTER_THRESHOLD, StateView } from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { DialogShell } from '../../patterns/DialogShell'
import { ListRow } from '../../patterns/ListRow'
import { matchesAllTerms } from '../../patterns/quickFilter'
import { agentListHref } from './AgentRow'
import { NoMatches } from './NoMatches'
import { agentDisplayName, searchText, type AgentIndexRow } from './model'
import { possessive } from './reachWords'

const plainClick = (e: MouseEvent) =>
  !(e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0)

function sharedAgentLine(agent: AgentIndexRow): string | undefined {
  const owner = agent.ownership.owner_name ? possessive(agent.ownership.owner_name) : null
  return [owner, agent.role].filter(Boolean).join(' · ') || undefined
}

export function SharedAgentsDialog({
  open,
  brand,
  agents,
  error,
  onToggle,
  onOpen,
  onDismiss,
}: {
  open: boolean
  brand: string
  agents: AgentIndexRow[]
  error?: string
  onToggle: (agent: AgentIndexRow, listed: boolean) => void
  onOpen: (agent: AgentIndexRow) => void
  onDismiss: () => void
}) {
  const [term, setTerm] = useState('')
  const sorted = [...agents].sort((a, b) =>
    agentDisplayName(a, brand).localeCompare(agentDisplayName(b, brand)),
  )
  const shown = term.trim()
    ? sorted.filter((a) => matchesAllTerms(searchText(a, brand), term))
    : sorted

  const body = () => {
    if (agents.length === 0)
      return (
        <StateView
          state="empty"
          message="Nobody has shared an agent with you yet. When someone does, you can add it to your list here."
        />
      )
    if (shown.length === 0) return <NoMatches term={term} onClear={() => setTerm('')} />
    return (
      <section className="agents-simple__list" aria-label="Agents shared with you">
        {shown.map((agent) => {
          const name = agentDisplayName(agent, brand)
          const listed = agent.listed !== false
          return (
            <ListRow
              key={agent.id}
              href={agentListHref(agent.id)}
              clamp={1}
              mark={<AgentAvatar seed={agent.id} size={28} look={agent.avatar} />}
              title={name}
              sub={sharedAgentLine(agent)}
              action={
                <Button
                  type="button"
                  size="small"
                  variant="secondary"
                  aria-label={listed ? `Remove ${name} from your list` : `Add ${name} to your list`}
                  onClick={() => onToggle(agent, !listed)}
                >
                  {listed ? 'Remove' : 'Add'}
                </Button>
              }
              onClick={(e: MouseEvent<HTMLAnchorElement>) => {
                if (!plainClick(e)) return
                e.preventDefault()
                onOpen(agent)
              }}
            />
          )
        })}
      </section>
    )
  }

  return (
    <DialogShell
      open={open}
      title="Shared with you"
      size="large"
      error={error}
      onDismiss={onDismiss}
      body="Add the agents you want in your list. The others stay shared with you and still open from a link."
      actions={
        <Button type="button" onClick={onDismiss}>
          Done
        </Button>
      }
    >
      {agents.length > QUICK_FILTER_THRESHOLD ? (
        <ListSearch
          count={agents.length}
          noun={{ one: 'shared agent', other: 'shared agents' }}
          value={term}
          onChange={setTerm}
        />
      ) : null}
      {body()}
    </DialogShell>
  )
}
