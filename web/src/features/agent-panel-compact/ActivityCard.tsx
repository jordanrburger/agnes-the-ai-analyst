import { useMemo, useState } from 'react'
import type { FacetSelection } from '../../patterns'
import type { ScheduleRow } from '../agent-schedules/types'
import type { AgentsListApi } from '../agents-list/api'
import { isRecipient, type AgentIndexRow } from '../agents-list/model'
import { RunsIndex } from '../agent-conversation/RunsIndex'
import { useRunHistory } from '../agent-conversation/RunsTab'
import { runFacets, type IndexRun } from '../agent-conversation/runIndex'
import { PanelCard } from './PanelCard'

export function ActivityCard({
  agent,
  client,
  schedules,
  onDetail,
}: {
  agent: AgentIndexRow
  client: AgentsListApi
  schedules: ScheduleRow[]
  onDetail: (id: string) => void
}) {
  const [selection, setSelection] = useState<FacetSelection>({})
  const history = useRunHistory(client, agent.slug ?? '', isRecipient(agent))
  const runs: IndexRun[] = history.data?.pages.flatMap((p) => p.data) ?? []
  const facets = useMemo(
    () =>
      runFacets(
        schedules.map((s) => s.name),
        (r) => schedules.find((s) => s.id === r.trigger_ref)?.name,
      ),
    [schedules],
  )
  if (!history.isError && runs.length === 0) return null
  return (
    <PanelCard card="activity" title="Activity">
      <RunsIndex
        runs={runs}
        facets={facets}
        selection={selection}
        onSelection={setSelection}
        scheduleNameOf={(r) =>
          schedules.length > 1 ? schedules.find((s) => s.id === r.trigger_ref)?.name : undefined
        }
        selectedId={null}
        onSelect={(r) => onDetail(r.id)}
        hasMore={Boolean(history.hasNextPage)}
        fetchingMore={history.isFetchingNextPage}
        onMore={() => void history.fetchNextPage()}
        state={history.isError ? 'error' : 'ready'}
      />
    </PanelCard>
  )
}
