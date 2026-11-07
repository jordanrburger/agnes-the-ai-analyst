import { useInfiniteQuery } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import type { FacetSelection } from '../../patterns'
import type { ScheduleRow } from '../agent-schedules/types'
import type { AgentsListApi } from '../agents-list/api'
import { isRecipient, type AgentIndexRow } from '../agents-list/model'
import { RunsIndex } from '../agent-conversation/RunsIndex'
import { runFacets, type IndexRun } from '../agent-conversation/runIndex'
import { CardFailed } from './CardFailed'
import { REFRESH_MS } from './model'
import { PanelCard } from './PanelCard'

const FIRST_PAGE: string | undefined = undefined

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
  const slug = agent.slug ?? ''
  const recipient = isRecipient(agent)
  const history = useInfiniteQuery({
    queryKey: ['agent-panel-activity', slug, recipient ? 'mine' : 'all'],
    queryFn: ({ pageParam }) =>
      client.runs(slug, pageParam, recipient ? { limit: 25, mine: true } : { limit: 25 }),
    initialPageParam: FIRST_PAGE,
    getNextPageParam: (last) => (last.has_more ? (last.next_cursor ?? undefined) : undefined),
    enabled: Boolean(slug),
    refetchInterval: REFRESH_MS,
    retry: false,
  })
  const runs: IndexRun[] = history.data?.pages.flatMap((p) => p.data) ?? []
  const facets = useMemo(
    () =>
      runFacets(
        schedules.map((s) => s.name),
        (r) => schedules.find((s) => s.id === r.trigger_ref)?.name,
      ),
    [schedules],
  )
  if (history.isError && runs.length === 0)
    return (
      <PanelCard card="activity" title="Activity">
        <CardFailed message="Runs could not be loaded." onRetry={() => void history.refetch()} />
      </PanelCard>
    )
  if (runs.length === 0) return null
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
        state="ready"
      />
      {history.isFetchNextPageError ? (
        <CardFailed
          message="Older runs could not be loaded."
          onRetry={() => void history.fetchNextPage()}
        />
      ) : null}
    </PanelCard>
  )
}
