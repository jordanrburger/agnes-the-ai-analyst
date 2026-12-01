import { Button, Tooltip } from '@keboola/design'
import { PlusIcon } from '@keboola/design/icons'
import { Fragment, type ReactNode } from 'react'
import {
  DisplayMenu,
  FacetChips,
  FacetFilter,
  StateView,
  useFacetMenu,
  type FacetSelection,
  type IndexGroup,
} from '../../patterns'
import { ListPaneHeader } from '../../patterns/ListPaneHeader'
import { StatusMark } from '../../patterns/StatusMark'
import { appliedCount, type Facet } from '../../patterns/facets'
import { PHONE_QUERY, useNarrow } from '../../patterns/useNarrow'
import { useMotionEnv } from '../../patterns/motion/motionEnv'
import { AgentRow, onListKeys } from './AgentRow'
import {
  AGENT_FACETS,
  agentTabs,
  builderRetired,
  GROUPINGS,
  ORDERINGS,
  isRecipient,
  listsAsDraft,
  rowStatus,
  type AgentGrouping,
  type AgentIndexRow,
  type AgentOrdering,
  type AgentView,
  OWNER_MINE,
  OWNER_SHARED,
} from './model'
import { nextRunSlot, type ScheduledAgent } from './nextRun'
import { EmptyView, NoAgentsYet } from './NoAgentsYet'
import { NoMatches } from './NoMatches'
import type { AgentTemplateItem } from './templateModel'

export interface TemplateFilter {
  facets: Facet<AgentTemplateItem>[]
  rows: AgentTemplateItem[]
  selection: FacetSelection
  onChange: (next: FacetSelection) => void
}

function GroupTitle({ label }: { label: string }) {
  return <h2 className="agents-split__group-title">{label}</h2>
}

function statusEnd(agent: AgentIndexRow): ReactNode {
  const status = rowStatus(agent)
  if (status) return <StatusMark tone={status.tone} label={status.label} quiet />
  return listsAsDraft(agent) ? <StatusMark tone="draft" /> : null
}

function nextRunEnd(item: ScheduledAgent): ReactNode {
  const slot = nextRunSlot(item)
  if (!slot.problem && !slot.words) return null
  return (
    <span className="agents-row__next">
      {slot.problem ? (
        <StatusMark tone={slot.problem.tone} label={slot.problem.label} compact />
      ) : null}
      {slot.words}
    </span>
  )
}

export function AgentsList({
  brand,
  rows,
  visible,
  arranged,
  groups,
  scheduledAgents,
  openId,
  view,
  onView,
  needsYou,
  notices,
  state,
  schedulesState = 'ready',
  onRetry,
  onRetrySchedules,
  term,
  onTerm,
  selection,
  onSelection,
  grouping,
  onGrouping,
  ordering,
  onOrdering,
  showDrafts,
  onShowDrafts,
  onResetDisplay,
  onNew,
  onOpen,
  onClearSearch,
  emptyMine,
  templatesBody,
  templateFilter,
  mainOpen = true,
  under,
  canChat = false,
}: {
  brand: string
  rows: AgentIndexRow[]
  visible: AgentIndexRow[]
  arranged: AgentIndexRow[]
  groups?: IndexGroup<AgentIndexRow>[]
  scheduledAgents: { active: ScheduledAgent[]; paused: AgentIndexRow[] }
  openId: string | undefined
  view: AgentView
  onView: (next: AgentView, replace?: boolean) => void
  needsYou: number
  notices: ReactNode
  state: 'loading' | 'failed' | 'ready'
  schedulesState?: 'loading' | 'failed' | 'ready'
  onRetry: () => void
  onRetrySchedules: () => void
  term: string
  onTerm: (q: string) => void
  selection: FacetSelection
  onSelection: (next: FacetSelection) => void
  grouping: AgentGrouping
  onGrouping: (next: AgentGrouping) => void
  ordering: AgentOrdering
  onOrdering: (next: AgentOrdering) => void
  showDrafts: boolean
  onShowDrafts: (show: boolean) => void
  onResetDisplay: () => void
  onNew: () => void
  onOpen: (agent: AgentIndexRow) => void
  onClearSearch: () => void
  emptyMine?: ReactNode
  templatesBody?: ReactNode
  templateFilter?: TemplateFilter
  mainOpen?: boolean
  under?: (agent: AgentIndexRow) => ReactNode
  canChat?: boolean
}) {
  const phone = useNarrow(PHONE_QUERY)
  const nextLook = useMotionEnv().look
  const menu = useFacetMenu()
  const templateMenu = useFacetMenu()
  const scheduledView = view === 'scheduled'
  const templatesView = view === 'templates'
  const all = view === 'all'
  const shown = scheduledView
    ? [...scheduledAgents.active.map((i) => i.agent), ...scheduledAgents.paused]
    : arranged
  const focusId = shown.some((a) => a.id === openId) ? openId : shown[0]?.id
  const pills = agentTabs(!nextLook && !builderRetired()).map((v) => ({
    value: v.value,
    label: v.label,
    count: v.value === 'needs_you' && needsYou > 0 ? needsYou : undefined,
  }))
  const row = (agent: AgentIndexRow, end: ReactNode, quiet = false) => (
    <Fragment key={agent.id}>
      <AgentRow
        agent={agent}
        brand={brand}
        open={agent.id === openId && mainOpen}
        focusable={agent.id === focusId}
        quiet={quiet}
        end={end}
        onOpen={onOpen}
      />
      {under?.(agent)}
    </Fragment>
  )
  const agentRow = (agent: AgentIndexRow) => row(agent, statusEnd(agent), listsAsDraft(agent))

  const body = () => {
    if (view === 'templates') return templatesBody ?? null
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
    if (scheduledView && schedulesState === 'loading')
      return <StateView state="loading" message="Loading schedules…" />
    if (scheduledView && schedulesState === 'failed')
      return (
        <StateView
          state="failed"
          message="Couldn't load schedules."
          action={
            <Button type="button" variant="secondary" onClick={onRetrySchedules}>
              Retry
            </Button>
          }
        />
      )
    if (all && rows.length === 0) return <NoAgentsYet onNew={onNew} canChat={canChat} />
    if (shown.length === 0) {
      if (!term && emptyMine && onlyOwner(selection, OWNER_MINE)) return emptyMine
      if (!term && !scheduledView && rows.length > 0 && onlyOwner(selection, OWNER_SHARED))
        return <StateView state="empty" message="Nobody has shared an agent with you yet." />
      if (term || (!scheduledView && appliedCount(selection) > 0))
        return <NoMatches term={term} onClear={onClearSearch} />
      if (visible.length > 0 && all) return <NoMatches onClear={onResetDisplay} />
      return (
        <EmptyView view={view} onNew={onNew} hasShared={rows.some(isRecipient)} canChat={canChat} />
      )
    }
    if (scheduledView)
      return (
        <>
          <section className="agents-split__group" aria-label="Scheduled agents">
            {scheduledAgents.active.map((item) => row(item.agent, nextRunEnd(item)))}
          </section>
          {scheduledAgents.paused.length ? (
            <section className="agents-split__group" aria-label="Paused">
              <GroupTitle label="Paused" />
              {scheduledAgents.paused.map((agent) => {
                const status = rowStatus(agent)
                return row(
                  agent,
                  status && status.tone !== 'running' ? (
                    <StatusMark tone={status.tone} label={status.label} quiet />
                  ) : null,
                )
              })}
            </section>
          ) : null}
        </>
      )
    if (groups) {
      return (
        <>
          {groups.map((g) => (
            <section
              key={g.key}
              className="agents-split__group"
              aria-label={g.label ? String(g.label) : 'Other agents'}
            >
              {g.label ? <GroupTitle label={String(g.label)} /> : null}
              {g.rows.map(agentRow)}
            </section>
          ))}
        </>
      )
    }
    return (
      <section className="agents-split__group" aria-label="Agents">
        {arranged.map(agentRow)}
      </section>
    )
  }

  return (
    <div className="agents-split__list">
      <ListPaneHeader
        title="Agents"
        phone={phone}
        actions={
          <>
            {templatesView && templateFilter ? (
              <FacetFilter
                label="Filter templates"
                facets={templateFilter.facets}
                rows={templateFilter.rows}
                selection={templateFilter.selection}
                onChange={templateFilter.onChange}
                menu={templateMenu}
                counts
                trigger="icon"
              />
            ) : null}
            {scheduledView || templatesView ? null : (
              <FacetFilter
                label="Filter agents"
                facets={AGENT_FACETS}
                rows={rows}
                selection={selection}
                onChange={onSelection}
                menu={menu}
                counts
                trigger="icon"
              />
            )}
            {scheduledView || templatesView ? null : (
              <DisplayMenu
                compact
                ordering={{
                  items: ORDERINGS,
                  value: ordering,
                  onChange: (v) => onOrdering(v as AgentOrdering),
                }}
                grouping={
                  all
                    ? {
                        items: GROUPINGS,
                        value: grouping,
                        onChange: (v) => onGrouping(v as AgentGrouping),
                      }
                    : undefined
                }
                fields={
                  all
                    ? {
                        label: 'Show',
                        items: [{ key: 'drafts', label: 'Drafts' }],
                        shown: showDrafts ? ['drafts'] : [],
                        onChange: (next) => onShowDrafts(next.includes('drafts')),
                      }
                    : undefined
                }
                changed={ordering !== 'name' || grouping !== 'none' || !showDrafts}
                onReset={onResetDisplay}
              />
            )}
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
        tabs={{
          label: 'Show agents',
          items: pills,
          value: view,
          onChange: (v, via) => onView(v as AgentView, via === 'keyboard'),
        }}
        fillViews
        search={{
          label: templatesView ? 'Search templates' : 'Search agents',
          placeholder: templatesView ? 'Search templates…' : 'Search agents…',
          value: term,
          onChange: onTerm,
        }}
      />
      {templatesView && templateFilter && appliedCount(templateFilter.selection) > 0 ? (
        <div className="agents-split__chips">
          <FacetChips
            facets={templateFilter.facets}
            selection={templateFilter.selection}
            onChange={templateFilter.onChange}
            onEdit={(key) => templateMenu.openAt(key)}
          />
        </div>
      ) : null}
      {!scheduledView && !templatesView && appliedCount(selection) > 0 ? (
        <div className="agents-split__chips">
          <FacetChips
            facets={AGENT_FACETS}
            selection={selection}
            onChange={onSelection}
            onEdit={(key) => menu.openAt(key)}
          />
        </div>
      ) : null}
      {notices ? <div className="agents-split__notes">{notices}</div> : null}
      <div className="agents-split__scroll" onKeyDown={onListKeys}>
        {body()}
      </div>
    </div>
  )
}

function onlyOwner(selection: FacetSelection, owner: string): boolean {
  const picked = selection.owner ?? []
  return picked.length === 1 && picked[0] === owner
}
