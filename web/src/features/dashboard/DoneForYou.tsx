import { AppLink, ListRow, StateView, Timestamp } from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { LandingList, LandingSection } from '../../patterns/LandingPage'
import { keepAcronyms } from '../../patterns/titleText'
import type { AgentIndexRow } from '../agents-list/model'
import type { AgentResult, Loaded } from './api'
import { reportHeadline } from './model'

export const DONE_SHOWN = 3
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
}: {
  results: Loaded<AgentResult[]>
  agents: Loaded<AgentIndexRow[]>
}) {
  const rows = doneRows(results ?? [])
  return (
    <LandingSection
      id={DONE_ID}
      title="Done for you"
      aside={<AppLink href="/agents">All agents</AppLink>}
    >
      {results === undefined ? (
        <StateView state="loading" message="Checking what your agents finished" />
      ) : results === null ? (
        <StateView state="empty" message="Your agents’ recent work couldn’t be loaded." />
      ) : rows.length === 0 ? (
        <StateView state="empty" message="Your agents haven’t finished anything this week." />
      ) : (
        <LandingList label="Done for you">
          {rows.map(({ run, schedule }) => {
            const agent = agents?.find((row) => row.id === schedule.agent_id)
            return (
              <ListRow
                key={schedule.id}
                size="large"
                href={`/agents?open=${encodeURIComponent(schedule.agent_id)}&run=${encodeURIComponent(run.id)}`}
                mark={
                  <AgentAvatar
                    seed={schedule.agent_id}
                    size={40}
                    kind={agent?.is_default ? 'default' : 'named'}
                    look={agent?.avatar}
                  />
                }
                title={keepAcronyms(schedule.name)}
                sub={reportHeadline(run.summary) ?? 'Finished'}
                meta={<Timestamp value={run.finished_at!} mode="relative" />}
                clamp={1}
              />
            )
          })}
        </LandingList>
      )}
    </LandingSection>
  )
}
