import { useState } from 'react'
import { ActivityList, dateTime, FactList, type Fact } from '../../patterns'
import type { ActivityRowItem } from '../../patterns/ActivityList'
import { SectionCard } from '../../patterns/SectionCard'
import { budgetText, milestoneText, progressText, runElapsed, startedBy, stepMark } from './runs'
import type { RunConsole as RunConsoleData, WorkflowRun } from './types'

function countWord(state: string): string {
  return state === 'pending' ? 'Not reached yet' : stepMark({ state }).label
}

export function RunConsoleView({ data, run }: { data: RunConsoleData; run: WorkflowRun }) {
  const [now] = useState(() => new Date())
  const elapsed = runElapsed(run, now)
  const facts: Fact[] = [
    { label: 'Started by', value: startedBy({ ...run, initiator_name: data.initiator_name }) },
    { label: 'Time', value: elapsed },
    { label: 'Budget', value: budgetText(data.budget) },
    ...Object.entries(data.progress.counts).map(([state, count]) => ({
      label: countWord(state),
      value: String(count),
    })),
  ]
  const items: ActivityRowItem[] = data.activity.map((entry, index) => ({
    id: `${index}-${entry.kind}-${entry.at}`,
    tone: 'stopped',
    title: milestoneText(entry),
    when: dateTime(entry.at, now),
  }))
  return (
    <>
      <SectionCard
        id="workflow-run-progress"
        title="Progress"
        description={progressText(data.progress, elapsed)}
      >
        <FactList facts={facts} layout="properties" label="About this run's progress" />
      </SectionCard>
      <SectionCard
        id="workflow-run-activity"
        title="Activity"
        description="Recorded milestones only. Waiting and retries between them are not timed."
      >
        <ActivityList label="Activity (recorded milestones)" layout="compact" items={items} />
      </SectionCard>
    </>
  )
}
