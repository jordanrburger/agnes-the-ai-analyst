import { Button } from '@keboola/design'
import type { ReactNode } from 'react'
import { AppLink, Timestamp } from '../../patterns'
import { formatNumber } from '../../patterns/numberFormat'
import { SectionFailed } from '../../patterns/SectionEmpty'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { LandingSection } from '../../patterns/LandingPage'
import { keepAcronyms } from '../../patterns/titleText'
import type { AgentIndexRow } from '../agents-list/model'
import type { AgentResult, Loaded } from './api'
import { reportHeadline } from './model'
import { LoadingRows } from './YourDay'
import { lastShape, useRememberShape } from './lastShape'
import { useWeekRunCount, useWeekShown } from './UpNext'

export const DONE_SHOWN = 4
export const DONE_ID = 'home-done-for-you'

export function doneRows(results: AgentResult[]): AgentResult[] {
  const seen = new Set<string>()
  return results
    .filter(({ schedule }) => {
      if (seen.has(schedule.id)) return false
      seen.add(schedule.id)
      return true
    })
    .slice(0, DONE_SHOWN)
}

export function DoneForYou({
  results,
  agents,
  onRetry,
  before,
}: {
  results: Loaded<AgentResult[]>
  agents: Loaded<AgentIndexRow[]>
  onRetry?: () => void
  before?: ReactNode
}) {
  const rows = doneRows(results ?? [])
  const weekShown = useWeekShown()
  const weekRuns = useWeekRunCount()
  useRememberShape('done', results ? (weekShown ? 0 : rows.length) : undefined)
  const remembered = lastShape('done')
  return (
    <LandingSection
      id={DONE_ID}
      title="Done for you"
      aside={
        <Button asChild variant="invisible" size="small">
          <AppLink href="/agents">All agents</AppLink>
        </Button>
      }
      quietPending={results === undefined && remembered === 0}
      quiet={results && rows.length === 0 && !weekRuns ? 'Nothing finished this week' : undefined}
    >
      {before}
      {results === undefined ? (
        remembered === 0 ? null : (
          <LoadingRows count={Math.min(remembered ?? 2, 2)} />
        )
      ) : results === null ? (
        <SectionFailed title="Your agents’ recent work couldn’t be loaded" onRetry={onRetry} />
      ) : rows.length === 0 || weekShown ? null : (
        <ul className="landing-agent-cards" aria-label="Done for you">
          {rows.map(({ run, schedule }) => {
            const agent = agents?.find((row) => row.id === schedule.agent_id)
            const waits = schedule.attention_count
            return (
              <li key={schedule.id} className="landing-agent-cards__item">
                <AppLink
                  className="landing-agent-card"
                  href={`/agents?open=${encodeURIComponent(schedule.agent_id)}&run=${encodeURIComponent(run.id)}`}
                >
                  <AgentAvatar
                    seed={schedule.agent_id}
                    size={32}
                    kind={agent?.is_default ? 'default' : 'named'}
                    look={agent?.avatar}
                  />
                  <span className="landing-agent-card__text">
                    <span className="landing-agent-card__name">
                      {keepAcronyms(agent?.name ?? schedule.name)}
                    </span>
                    <span className="landing-agent-card__did">
                      <Timestamp value={run.finished_at!} mode="relative" focusable={false} />
                      {' · '}
                      {reportHeadline(run.summary) ?? 'Finished'}
                    </span>
                    <span className="landing-agent-card__meta">
                      {[
                        agent?.name && agent.name !== schedule.name && keepAcronyms(schedule.name),
                        waits > 0 && `${formatNumber(waits)} waiting for you in Needs you`,
                        schedule.schedule_label,
                      ]
                        .filter(Boolean)
                        .join(' · ')}
                    </span>
                  </span>
                </AppLink>
              </li>
            )
          })}
        </ul>
      )}
    </LandingSection>
  )
}
