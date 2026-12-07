import {
  ActivityList,
  formatTimestamp,
  FactList,
  Note,
  type Fact,
  type StatusTone,
} from '../../patterns'
import type { ActivityRowItem } from '../../patterns/ActivityList'
import { SectionCard } from '../../patterns/SectionCard'
import { STATUS_WORDS } from '../../patterns/statusWords'
import type { StepTitles } from './present'
import { costFact, milestoneText, progressText, runElapsed, runMark, stepMark } from './runs'
import type { RunActivity, RunConsole as RunConsoleData, WorkflowRun } from './types'
import { useNow } from './useNow'

const LOUD: ReadonlySet<StatusTone> = new Set(['failed', 'needs-you', 'stuck'])

function toneOf(entry: RunActivity): StatusTone {
  let tone: StatusTone = 'nothing-new'
  if (entry.kind === 'run_finished')
    tone = runMark({ state: entry.state ?? '', cancel_requested_at: null }).tone
  else if (entry.kind === 'step_finished') tone = stepMark({ state: entry.state ?? '' }).tone
  else if (entry.kind === 'approval_decided' && entry.state === 'rejected') tone = 'failed'
  else if (entry.kind === 'receipt_event' && entry.state === 'unknown') tone = 'needs-you'
  return LOUD.has(tone) ? tone : 'nothing-new'
}

function countMark(state: string) {
  return state === 'pending'
    ? { tone: 'scheduled' as const, label: STATUS_WORDS.scheduled }
    : stepMark({ state })
}

function countsByWord(counts: Record<string, number>): [string, number][] {
  const out = new Map<string, number>()
  for (const [state, count] of Object.entries(counts)) {
    const label = countMark(state).label
    out.set(label, (out.get(label) ?? 0) + count)
  }
  return [...out]
}

export function RunProgressView({ data, run }: { data: RunConsoleData; run: WorkflowRun }) {
  const now = useNow()
  const elapsed = runElapsed(run, now)
  const facts: Fact[] = [
    { label: 'Time', value: elapsed },
    { label: 'Cost', value: costFact(data.cost) },
    ...countsByWord(data.progress.counts).map(([label, count]) => ({
      label,
      value: String(count),
    })),
  ]
  return (
    <SectionCard
      id="workflow-run-progress"
      title="Progress"
      description={progressText(data.progress, elapsed)}
    >
      <FactList facts={facts} layout="properties" label="About this run's progress" />
    </SectionCard>
  )
}

export function RunActivityView({ data, titles }: { data: RunConsoleData; titles?: StepTitles }) {
  const now = useNow()
  const items: ActivityRowItem[] = data.activity.map((entry, index) => ({
    id: `${index}-${entry.kind}-${entry.at}`,
    tone: toneOf(entry),
    title: milestoneText(entry, titles),
    when: formatTimestamp(entry.at, { now }),
  }))
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      {data.activity_truncated && (
        <Note tone="neutral" heading="Earlier milestones are not shown">
          Only the latest {data.activity.length} milestones are listed.
        </Note>
      )}
      <ActivityList
        search={{
          debt: 'A long run lists only its latest milestones; the console endpoint has no search over the rest.',
        }}
        label="Activity (recorded milestones)"
        layout="compact"
        items={items}
      />
    </div>
  )
}
