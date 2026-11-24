import { useQuery } from '@tanstack/react-query'
import { Button } from '@keboola/design'
import { useMemo, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import { RunDigest, type RunDigestItem } from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import type { ScheduleRow } from '../agent-schedules/types'
import type { AgentIndexRow } from '../agents-list/model'
import {
  buildDigest,
  dayStart,
  DIGEST_LABELS,
  DIGEST_TONES,
  type DigestBucket,
  type DigestLine,
  type RecentRuns,
} from './digest'
import { FixButton, isOneClick } from './FixButton'

export const RECENT_RUNS_KEY = 'agent-runs-recent'
export const DIGEST_REFRESH_MS = 60_000
const BUCKETS: DigestBucket[] = ['finished', 'failed', 'running', 'held', 'waiting']

export function useRecentRuns(api: ApiClient, enabled = true, now: Date = new Date()) {
  const since = dayStart(now).toISOString()
  return useQuery({
    queryKey: [RECENT_RUNS_KEY, since],
    queryFn: (): Promise<RecentRuns> =>
      unwrap(api.GET('/api/v1/agent-runs/recent', { params: { query: { since } } })),
    enabled,
    retry: false,
    refetchInterval: DIGEST_REFRESH_MS,
  })
}

export function digestCounts(counts: Record<DigestBucket, number>) {
  return BUCKETS.map((key) => ({
    key,
    count: counts[key],
    label: DIGEST_LABELS[key],
    tone: DIGEST_TONES[key],
  }))
}

export interface AgentsTodayProps {
  api: ApiClient
  agents: AgentIndexRow[] | null | undefined
  schedules: ScheduleRow[] | null | undefined
  defaultOpensHere?: boolean
  limit?: number
  title?: string
  link?: (href: string, children: ReactNode) => ReactNode
  onFollow?: (href: string) => void
}

function Mark({ line }: { line: DigestLine }) {
  return (
    <AgentAvatar
      seed={line.run.agent_id}
      size={20}
      kind={line.agent?.is_default ? 'default' : 'named'}
      look={line.agent?.avatar}
    />
  )
}

export function AgentsToday({
  api,
  agents,
  schedules,
  defaultOpensHere = true,
  limit = 4,
  title = 'Today',
  link,
  onFollow,
}: AgentsTodayProps) {
  const recent = useRecentRuns(api)
  const [all, setAll] = useState(false)
  const digest = useMemo(
    () => buildDigest(recent.data?.data ?? [], agents, schedules, defaultOpensHere),
    [recent.data, agents, schedules, defaultOpensHere],
  )
  if (!recent.data || recent.data.data.length === 0) return null
  const lines = digest.lines
  const shown = all ? lines : lines.slice(0, limit)
  const items: RunDigestItem[] = shown.map((line) => ({
    key: line.key,
    mark: <Mark line={line} />,
    title: line.name,
    detail: line.detail,
    tone: line.tone,
    href: line.href,
    action: isOneClick(line.fix) ? (
      <FixButton api={api} fix={line.fix} onFollow={onFollow} />
    ) : undefined,
  }))
  const hidden = lines.length - shown.length
  return (
    <RunDigest
      title={title}
      counts={digestCounts(digest.counts)}
      items={items}
      link={link}
      more={
        hidden > 0 || all ? (
          <Button type="button" variant="invisible" size="small" onClick={() => setAll(!all)}>
            {all ? 'Show less' : `Show ${hidden} more`}
          </Button>
        ) : undefined
      }
    />
  )
}

export function AgentsTodayLine({
  api,
  agents,
  schedules,
}: Pick<AgentsTodayProps, 'api' | 'agents' | 'schedules'>) {
  const recent = useRecentRuns(api)
  const digest = useMemo(
    () => buildDigest(recent.data?.data ?? [], agents, schedules),
    [recent.data, agents, schedules],
  )
  if (!recent.data || recent.data.data.length === 0) return null
  return (
    <div style={{ padding: '0 18px 4px 40px' }}>
      <RunDigest variant="line" title="Today" counts={digestCounts(digest.counts)} items={[]} />
    </div>
  )
}
