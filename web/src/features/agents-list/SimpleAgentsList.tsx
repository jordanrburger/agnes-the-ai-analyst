import { Button, Tooltip } from '@keboola/design'
import { PlusIcon } from '@keboola/design/icons'
import { Fragment, useEffect, useState, type ReactNode } from 'react'
import { formatNumber, KindTile, StateView, type OverflowMenuItem } from '../../patterns'
import { ListRow } from '../../patterns/ListRow'
import { pluralize } from '../../patterns/pluralize'
import { ListPaneHeader } from '../../patterns/ListPaneHeader'
import { matchesAllTerms } from '../../patterns/quickFilter'
import { PHONE_QUERY, useNarrow } from '../../patterns/useNarrow'
import { onListKeys } from './AgentRow'
import { AgnesRow } from './AgnesRow'
import { NoMatches } from './NoMatches'
import { SimpleAgentRow, type TopicToggle } from './SimpleAgentRow'
import { AgentListSkeleton, rememberedListRows, rememberListRows } from './skeletons'
import type { RowState } from './activity'
import { searchText, type AgentIndexRow } from './model'

export interface SimpleAgentsListProps {
  brand: string
  agnes: AgentIndexRow | undefined
  agents: AgentIndexRow[]
  openId: string | undefined
  state: 'loading' | 'failed' | 'ready'
  notices: ReactNode
  term: string
  onTerm: (term: string) => void
  menuFor: (agent: AgentIndexRow) => OverflowMenuItem[]
  stateFor: (agent: AgentIndexRow) => RowState
  onRetry: () => void
  onNew: () => void
  onOpen: (agent: AgentIndexRow) => void
  onRename: (agent: AgentIndexRow, name: string) => void
  renamingId: string | null
  onRenameDone: () => void
  shared: { total: number; listed: number }
  onShared: () => void
  under?: (agent: AgentIndexRow) => ReactNode
  display?: ReactNode
  preview?: boolean
  topicToggle?: (agent: AgentIndexRow) => TopicToggle | undefined
}

export function SimpleAgentsList({
  brand,
  agnes,
  agents,
  openId,
  state,
  notices,
  term,
  onTerm,
  menuFor,
  stateFor,
  onRetry,
  onNew,
  onOpen,
  onRename,
  renamingId,
  onRenameDone,
  shared,
  onShared,
  under,
  display,
  preview = true,
  topicToggle,
}: SimpleAgentsListProps) {
  const phone = useNarrow(PHONE_QUERY)
  const [skeletonRows] = useState(rememberedListRows)
  const rowCount = agents.length + (shared.total > 0 ? 1 : 0)
  const unfiltered = term.trim() === ''
  useEffect(() => {
    if (state === 'ready' && unfiltered) rememberListRows(rowCount)
  }, [state, unfiltered, rowCount])
  const searching = term.trim() !== ''
  const shown = searching
    ? agents.filter((a) => matchesAllTerms(searchText(a, brand), term))
    : agents
  const agnesShown =
    agnes && (!searching || matchesAllTerms(searchText(agnes, brand), term)) ? agnes : undefined
  const newAgent = (
    <Button type="button" variant="secondary" onClick={onNew}>
      New agent
    </Button>
  )

  const rows = () => {
    if (shown.length > 0)
      return (
        <section className="agents-simple__list" aria-label="Your agents">
          {shown.map((agent) => (
            <Fragment key={agent.id}>
              <SimpleAgentRow
                agent={agent}
                brand={brand}
                open={agent.id === openId}
                state={preview ? stateFor(agent) : { ...stateFor(agent), preview: null }}
                renaming={agent.id === renamingId}
                menu={menuFor(agent)}
                onOpen={onOpen}
                onRename={onRename}
                onRenameDone={onRenameDone}
                topicToggle={topicToggle?.(agent)}
                compact={!preview}
              />
              {under?.(agent)}
            </Fragment>
          ))}
        </section>
      )
    if (searching) return agnesShown ? null : <NoMatches term={term} onClear={() => onTerm('')} />
    return (
      <StateView
        state="empty"
        message="Agents you make show up here. Name one and tell it what to do."
        action={newAgent}
      />
    )
  }

  const body = () => {
    if (state === 'loading')
      return (
        <AgentListSkeleton rows={skeletonRows} label="Loading your agents…" compact={!preview} />
      )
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
        {agnesShown ? (
          <AgnesRow
            agent={agnesShown}
            brand={brand}
            open={agnesShown.id === openId}
            unread={stateFor(agnesShown).unread}
            menu={menuFor(agnesShown)}
            onOpen={onOpen}
          />
        ) : null}
        {agnesShown ? under?.(agnesShown) : null}
        {rows()}
        {shared.total > 0 && !searching ? (
          <section className="agents-simple__list" aria-label="Shared with you">
            <ListRow
              mark={<KindTile kind="agent" size={28} />}
              title="Shared with you"
              sub={`${pluralize(shared.total, 'agent')}, ${formatNumber(shared.listed)} in your list`}
              onClick={onShared}
            />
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
          <>
            {display}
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
          </>
        }
        search={{
          label: 'Search agents',
          placeholder: 'Search agents…',
          value: term,
          onChange: onTerm,
          collapsible: true,
        }}
      />
      {notices ? <div className="agents-split__notes">{notices}</div> : null}
      <div
        className="agents-split__scroll agents-simple"
        data-compact={preview ? undefined : ''}
        onKeyDown={onListKeys}
      >
        {body()}
      </div>
    </div>
  )
}
