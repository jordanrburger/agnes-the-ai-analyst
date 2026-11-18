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
}: {
  results: Loaded<AgentResult[]>
  agents: Loaded<AgentIndexRow[]>
  onRetry?: () => void
}) {
  const rows = doneRows(results ?? [])
  return (
    <LandingSection
      id={DONE_ID}
      title="Done for you"
      aside={
        <AppLink href="/agents" className="landing-card__link">
          All agents
        </AppLink>
      }
    >
      {results === undefined ? (
        <LoadingRows count={2} />
      ) : results === null ? (
        <SectionFailed title="Your agents’ recent work couldn’t be loaded" onRetry={onRetry} />
      ) : rows.length === 0 ? (
        <p className="landing-quiet tw:m-0">Your agents haven’t finished anything this week.</p>
      ) : (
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
                    <span className="landing-agent-card__name">{keepAcronyms(schedule.name)}</span>
                    <span className="landing-agent-card__did">
                      <Timestamp value={run.finished_at!} mode="relative" focusable={false} />
                      {' · '}
                      {reportHeadline(run.summary) ?? 'Finished'}
                    </span>
                    <span className="landing-agent-card__meta">
                      {[
                        waits > 0 && `Waits for you: ${formatNumber(waits)}`,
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
