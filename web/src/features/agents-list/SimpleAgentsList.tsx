import { Button, Tooltip } from '@keboola/design'
import { PlusIcon } from '@keboola/design/icons'
import { useState, type ReactNode } from 'react'
import { StateView, type OverflowMenuItem } from '../../patterns'
import { ListPaneHeader } from '../../patterns/ListPaneHeader'
import { QUICK_FILTER_THRESHOLD } from '../../patterns/quickFilter'
import { PHONE_QUERY, useNarrow } from '../../patterns/useNarrow'
import { onListKeys } from './AgentRow'
import { AgnesRow } from './AgnesRow'
import { NoMatches } from './NoMatches'
import { SimpleAgentRow } from './SimpleAgentRow'
import { matchesAgent, type AgentIndexRow } from './model'

export interface SimpleAgentsListProps {
  brand: string
  agnes: AgentIndexRow | undefined
  agents: AgentIndexRow[]
  openId: string | undefined
  state: 'loading' | 'failed' | 'ready'
  notices: ReactNode
  menuFor: (agent: AgentIndexRow) => OverflowMenuItem[]
  onRetry: () => void
  onNew: () => void
  onOpen: (agent: AgentIndexRow) => void
  onRename: (agent: AgentIndexRow, name: string) => void
  renamingId: string | null
  onRenameDone: () => void
}

export function SimpleAgentsList({
  brand,
  agnes,
  agents,
  openId,
  state,
  notices,
  menuFor,
  onRetry,
  onNew,
  onOpen,
  onRename,
  renamingId,
  onRenameDone,
}: SimpleAgentsListProps) {
  const phone = useNarrow(PHONE_QUERY)
  const [term, setTerm] = useState('')
  const searchable = agents.length > QUICK_FILTER_THRESHOLD
  const shown = searchable ? agents.filter((a) => matchesAgent(a, term, brand)) : agents
  const firstId = agnes?.id ?? shown[0]?.id
  const focusId = [agnes, ...shown].some((a) => a?.id === openId) ? openId : firstId

  const body = () => {
    if (state === 'loading') return <StateView state="loading" message="Loading your agents…" />
    if (state === 'failed')
      return (
        <StateView
          state="failed"
          message="Could not load your agents."
          action={
            <Button type="button" variant="secondary" onClick={onRetry}>
              Retry
            </Button>
          }
        />
      )
    return (
      <>
        {agnes ? (
          <AgnesRow
            agent={agnes}
            brand={brand}
            open={agnes.id === openId}
            focusable={agnes.id === focusId}
            onOpen={onOpen}
          />
        ) : null}
        {shown.length === 0 && term ? <NoMatches term={term} onClear={() => setTerm('')} /> : null}
        {shown.length > 0 ? (
          <section className="agents-simple__list" aria-label="Your agents">
            {shown.map((agent) => (
              <SimpleAgentRow
                key={agent.id}
                agent={agent}
                brand={brand}
                open={agent.id === openId}
                focusable={agent.id === focusId}
                renaming={agent.id === renamingId}
                menu={menuFor(agent)}
                onOpen={onOpen}
                onRename={onRename}
                onRenameDone={onRenameDone}
              />
            ))}
          </section>
        ) : null}
      </>
    )
  }

  return (
    <div className="agents-split__list">
      <ListPaneHeader
        title="Agents"
        phone={phone}
        actions={
          <Tooltip tooltip="New agent" triggerAsChild>
            <Button
              type="button"
              variant="invisible"
              size="icon-sm"
              aria-label="New agent"
              onClick={onNew}
            >
              <PlusIcon aria-hidden size={16} />
            </Button>
          </Tooltip>
        }
        search={
          searchable
            ? {
                label: 'Search agents',
                placeholder: 'Search agents…',
                value: term,
                onChange: setTerm,
              }
            : undefined
        }
      />
      {notices ? <div className="agents-split__notes">{notices}</div> : null}
      <div className="agents-split__scroll agents-simple" onKeyDown={onListKeys}>
        {body()}
      </div>
    </div>
  )
}
