import { Tabs, TabsContent } from '@keboola/design'
import { useState, type ReactNode } from 'react'
import { CodeBlock, AppLink, FactList, Note, StateView, StatusMark } from '../../patterns'
import type { ApiClient } from '../../api/client'
import type { StepEdit } from './editor/DiagramEditor'
import type { StatusTone } from '../../patterns/statusWords'
import { dateTime, durationText } from '../../patterns/moment'
import { workflowRunHref } from './paths'
import type { StepDetail, StepTitles } from './present'
import { QueryRows } from './QueryRows'
import { queryResultOf } from './queryResult'
import { agentTextOf, StepAnswer, supportCode } from './RunDetail'
import { approvalCause, approvalOf, previewOf, stepErrorCode, stepState } from './runs'
import { StepActivity } from './StepActivity'
import { StepSettingsTab } from './StepSettingsTab'
import { StepWaitPanel } from './StepWaitPanel'
import { answerRows } from './taskAnswer'
import type { AgentRunRef, FieldOrigin, RunStep } from './types'
import { useNow } from './useNow'

type Tab = 'run' | 'activity' | 'settings'

export interface StepCardProps {
  api: ApiClient
  workflowId: string
  runId: string
  instance?: boolean | null
  title: string
  kindLabel?: string
  status: { tone: StatusTone; label: string }
  steps: readonly RunStep[]
  sentBack: boolean
  finished: boolean
  agent?: AgentRunRef
  from: readonly string[]
  to: readonly string[]
  does: { text: string; details: StepDetail[] } | undefined
  origins: readonly FieldOrigin[]
  stepKey?: string
  edit?: StepEdit
  editReason?: string | null
  runVersion?: number | null
  onChange?: () => void
  onOpenTranscript: (agent: AgentRunRef) => void
  titles?: StepTitles
}

export function instanceLine(step: RunStep, now: Date): string {
  const started = step.started_at ? new Date(step.started_at).getTime() : null
  const finished = step.finished_at ? new Date(step.finished_at).getTime() : null
  return [
    step.attempts > 0 ? `attempt ${step.attempts} of ${step.max_attempts}` : null,
    step.started_at ? `started ${dateTime(step.started_at, now)}` : 'not started',
    started !== null && finished !== null ? `took ${durationText(finished - started)}` : null,
  ]
    .filter(Boolean)
    .join(' · ')
}

function Output({ step, title }: { step: RunStep; title: string }) {
  const query = queryResultOf(step.output)
  if (query) return <QueryRows result={query} output={step.output} title={title} />
  const answer = answerRows(step.output, agentTextOf(step))
  if (answer) return <StepAnswer rows={answer} title={title} exactSwitch />
  const preview = previewOf(step.output)
  return preview !== null ? (
    <CodeBlock code={preview} label={`Output of ${step.step_path}`} wrap />
  ) : null
}

function Outcome({ step, title, sentBack }: { step: RunStep; title: string; sentBack: boolean }) {
  const approval = approvalOf(step)
  const refusal = approval && approval.outcome !== 'approved' ? approval : null
  const raw = typeof step.decision?.error === 'string' ? step.decision.error : null
  const error = refusal && raw ? approvalCause(refusal, title) : raw
  const stopped = stepState(step) === 'cancelled'
  if (sentBack)
    return (
      <Note tone="neutral" heading="This round was sent back for rework">
        {error ?? 'An approval in this round was refused, so the next round replaced it.'}
      </Note>
    )
  if (!error) return null
  return (
    <Note
      tone={stopped ? 'neutral' : 'danger'}
      heading={stopped ? 'This step was stopped' : 'This step failed'}
      details={supportCode(stepErrorCode(step))}
    >
      {error}
    </Note>
  )
}

function InThisRun({
  steps,
  title,
  sentBack,
  finished,
  from,
  to,
  link,
  waits,
}: Pick<StepCardProps, 'steps' | 'title' | 'sentBack' | 'finished' | 'from' | 'to'> & {
  link: ReactNode
  waits?: ReactNode
}) {
  const now = useNow()
  const last = steps[steps.length - 1]
  const flow = [
    ...(from.length > 0 ? [{ label: 'From', value: from.join(', ') }] : []),
    ...(to.length > 0 ? [{ label: 'To', value: to.join(', ') }] : []),
  ]
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      {last === undefined ? (
        <span className="tw:text-sm tw:text-muted-foreground">
          {finished ? "This step didn't run in this run." : "This step hasn't run yet in this run."}
        </span>
      ) : (
        <>
          <Outcome step={last} title={title} sentBack={sentBack} />
          {waits}
          <Output step={last} title={title} />
        </>
      )}
      {flow.length > 0 && <FactList layout="properties" label="Where it sits" facts={flow} />}
      {last !== undefined && (
        <span className="tw:text-sm tw:text-muted-foreground">
          {steps.length > 1 ? `Ran ${steps.length} times, showing the latest · ` : ''}
          {instanceLine(last, now)}
        </span>
      )}
      {link}
    </div>
  )
}

export function StepCard({
  api,
  workflowId,
  runId,
  instance,
  title,
  kindLabel,
  status,
  steps,
  sentBack,
  finished,
  agent,
  from,
  to,
  does,
  origins,
  stepKey,
  edit,
  editReason,
  runVersion,
  onChange,
  onOpenTranscript,
  titles,
}: StepCardProps) {
  const [wanted, setWanted] = useState<Tab>('run')
  const tab = wanted === 'activity' && !agent ? 'run' : wanted
  const last = steps[steps.length - 1]
  const working = last !== undefined && stepState(last) === 'running'
  const agentName = agent ? (agent.agent_name ?? agent.agent_slug ?? null) : null
  return (
    <div className="tw:flex tw:flex-col tw:gap-3 tw:text-left">
      <div className="tw:flex tw:flex-col tw:gap-1">
        <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2 tw:text-xs tw:text-muted-foreground">
          {kindLabel && <span>{kindLabel}</span>}
          <StatusMark {...status} />
        </div>
        <span className="tw:text-sm tw:font-semibold tw:wrap-anywhere">{title}</span>
        {agentName && (
          <span className="tw:text-xs tw:text-muted-foreground tw:wrap-anywhere">
            Agent: {agentName}
          </span>
        )}
      </div>
      <Tabs
        compact
        rootClassName="tw:gap-3"
        aria-label={`About ${title}`}
        triggers={[
          { value: 'run' as Tab, title: 'In this run' },
          ...(agent ? [{ value: 'activity' as Tab, title: 'Activity' }] : []),
          { value: 'settings' as Tab, title: 'Step settings' },
        ]}
        value={tab}
        onValueChange={(next) => setWanted(next)}
      >
        <TabsContent value="run">
          <InThisRun
            steps={steps}
            title={title}
            sentBack={sentBack}
            finished={finished}
            from={from}
            to={to}
            waits={
              last?.waits_for && titles ? (
                <StepWaitPanel
                  api={api}
                  workflowId={workflowId}
                  runId={runId}
                  step={last}
                  titles={titles}
                />
              ) : undefined
            }
            link={
              <AppLink href={workflowRunHref(workflowId, runId, instance)}>Open this run</AppLink>
            }
          />
        </TabsContent>
        {agent && (
          <TabsContent value="activity">
            <StepActivity
              api={api}
              agent={agent}
              working={working}
              onOpenTranscript={onOpenTranscript}
            />
          </TabsContent>
        )}
        <TabsContent value="settings">
          <StepSettingsTab
            api={api}
            stepKey={stepKey}
            does={does}
            origins={origins}
            edit={edit}
            reason={editReason}
            runVersion={runVersion}
            onChange={onChange}
          />
        </TabsContent>
      </Tabs>
    </div>
  )
}
