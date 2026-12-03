import { Tabs, TabsContent } from '@keboola/design'
import { useMemo, useState, type ReactNode } from 'react'
import { CodeBlock, Note, Segmented } from '../../patterns'
import type { ApiClient } from '../../api/client'
import type { FlowLane } from '../../patterns/flowLayout'
import { agentsListApi } from '../agents-list/api'
import { useRunTranscript } from '../agents-list/Transcript'
import { activityOf } from './activityModel'
import type { MarkdownView } from './ApprovalContent'
import { outputSummary } from './passes'
import type { StepEdit } from './editor/DiagramEditor'
import type { StatusTone } from '../../patterns/statusWords'
import { dateTime, durationText } from '../../patterns/moment'
import { PartyMark } from './PartyMark'
import type { StepDetail, StepTitles } from './present'
import { QueryRows } from './QueryRows'
import { queryResultOf } from './queryResult'
import { agentTextOf, StepAnswer, supportCode } from './RunDetail'
import {
  approvalCause,
  approvalOf,
  previewOf,
  simulatedReceipt,
  stepErrorCode,
  stepState,
  waitsForSession,
} from './runs'
import { StepActivity } from './StepActivity'
import { StepCardHead } from './StepCardHead'
import { StepSettingsTab } from './StepSettingsTab'
import { StepWaitPanel } from './StepWaitPanel'
import { answerRows, personDecisionAnswer } from './taskAnswer'
import type { AgentRunRef, FieldOrigin, RunStep } from './types'
import { useNow } from './useNow'

type Tab = 'run' | 'activity' | 'settings'

export interface StepParty {
  title: string
  lane?: FlowLane
}

export interface StepCardProps {
  api: ApiClient
  workflowId: string
  runId: string
  title: string
  kindLabel?: string
  taken?: string
  asksApproval?: boolean
  status: { tone: StatusTone; label: string }
  steps: readonly RunStep[]
  sentBack: boolean
  finished: boolean
  agent?: AgentRunRef
  from: readonly StepParty[]
  to: readonly StepParty[]
  lane?: FlowLane
  onClose?: () => void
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
  const [view, setView] = useState<MarkdownView>('preview')
  const query = queryResultOf(step.output)
  const answer = query ? null : answerRows(step.output, agentTextOf(step))
  const preview = query || answer ? null : previewOf(step.output)
  if (!query && !answer && preview === null) return null
  const markdown = answer?.some((row) => row.kind === 'markdown') === true
  return (
    <section
      aria-label="Output"
      className="tw:flex tw:flex-col tw:gap-2 tw:rounded-lg tw:bg-muted tw:px-3 tw:pt-2"
      style={{ paddingBottom: '0.75rem' }}
    >
      <div className="tw:flex tw:min-h-6 tw:items-center tw:justify-between tw:gap-2">
        <span className="tw:text-xs tw:text-muted-foreground">Output</span>
        {markdown && (
          <Segmented
            type="single"
            size="small"
            aria-label="Show the output as"
            value={view}
            onValueChange={(next: string) => next && setView(next as MarkdownView)}
          >
            <Segmented.Item value="preview">Preview</Segmented.Item>
            <Segmented.Item value="exact">Exact text</Segmented.Item>
          </Segmented>
        )}
      </div>
      {query ? (
        <QueryRows result={query} output={step.output} title={title} />
      ) : answer ? (
        <StepAnswer rows={answer} title={title} view={view} />
      ) : (
        <CodeBlock code={preview ?? ''} label={`Output of ${step.step_path}`} wrap />
      )}
    </section>
  )
}

function useActivityCount(api: ApiClient, agent: AgentRunRef | undefined): number | null {
  const client = useMemo(() => agentsListApi(api), [api])
  const pages = useRunTranscript(
    client,
    agent?.agent_id ?? '',
    agent?.agent_run_id ?? '',
    agent !== undefined,
  )
  return useMemo(() => {
    if (!agent || !pages.data) return null
    const model = activityOf(pages.data.pages.flatMap((page) => page.messages))
    const count =
      (model.task === null ? 0 : 1) + model.tools.length + (model.reply === null ? 0 : 1)
    return count > 0 ? count : null
  }, [agent, pages.data])
}

function Parties({ label, parties }: { label: string; parties: readonly StepParty[] }) {
  if (parties.length === 0) return null
  return (
    <>
      <dt className="tw:text-muted-foreground">{label}</dt>
      <dd className="tw:m-0 tw:flex tw:min-w-0 tw:flex-col tw:gap-1">
        {parties.map((party) => (
          <span key={party.title} className="tw:flex tw:min-w-0 tw:items-center tw:gap-1.5">
            {party.lane && <PartyMark lane={party.lane} />}
            {party.lane && <span className="tw:shrink-0">{party.lane.label} ·</span>}
            <span className="tw:truncate tw:text-muted-foreground" title={party.title}>
              {party.title}
            </span>
          </span>
        ))}
      </dd>
    </>
  )
}

function Outcome({
  step,
  title,
  sentBack,
  done,
}: {
  step: RunStep
  title: string
  sentBack: boolean
  done: boolean
}) {
  const approval = approvalOf(step)
  const refusal = approval && approval.outcome !== 'approved' ? approval : null
  const raw = typeof step.decision?.error === 'string' ? step.decision.error : null
  const error = refusal ? approvalCause(refusal, title) : raw
  const stopped = stepState(step) === 'cancelled' && !done
  if (sentBack)
    return (
      <Note tone="neutral" heading="This round was sent back for rework">
        {error ?? 'An approval in this round was refused, so the next round replaced it.'}
      </Note>
    )
  if (!error && !stopped) return null
  return (
    <Note
      tone={refusal ? 'warn' : stopped ? 'neutral' : 'danger'}
      heading={
        refusal
          ? refusal.outcome === 'expired'
            ? 'This approval ran out'
            : 'This approval was refused'
          : stopped
            ? 'This step was stopped'
            : 'This step failed'
      }
      details={supportCode(stepErrorCode(step))}
    >
      {error ?? 'The run was stopped while this step ran.'}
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
  taken,
  asksApproval,
  waits,
  person,
  done,
}: Pick<
  StepCardProps,
  'steps' | 'title' | 'sentBack' | 'finished' | 'from' | 'to' | 'taken' | 'asksApproval'
> & {
  waits?: ReactNode
  person: boolean
  done: boolean
}) {
  const now = useNow()
  const last = steps[steps.length - 1]
  const goesOn = last !== undefined && stepState(last) === 'succeeded'
  const answered = person && goesOn ? personDecisionAnswer(last.output) : null
  const simulated =
    goesOn &&
    (simulatedReceipt(last) !== null ||
      (typeof last.output === 'object' &&
        last.output !== null &&
        (last.output as Record<string, unknown>).simulated === true))
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      {last === undefined ? (
        <span className="tw:text-sm tw:text-muted-foreground">
          {finished ? "This step didn't run in this run." : "This step hasn't run yet in this run."}
        </span>
      ) : (
        <>
          <Outcome step={last} title={title} sentBack={sentBack} done={done} />
          {waits}
          {taken && <p className="tw:m-0 tw:text-sm">{taken}</p>}
          {answered ? (
            <div className="tw:flex tw:flex-col tw:gap-1 tw:text-sm">
              <p className="tw:m-0 tw:font-medium">{`Answered: ${answered.verdict}`}</p>
              {answered.note && <p className="tw:m-0 tw:whitespace-pre-wrap">{answered.note}</p>}
            </div>
          ) : simulated ? (
            <p className="tw:m-0 tw:text-sm">
              {asksApproval
                ? 'Test run: nothing was changed, and the approval was simulated, so nobody was asked.'
                : 'Test run: nothing was changed.'}
            </p>
          ) : (
            <>
              {stepState(last) === 'succeeded' && outputSummary(last.output) !== null && (
                <p className="tw:m-0 tw:text-sm">{outputSummary(last.output)}</p>
              )}
              <Output step={last} title={title} />
            </>
          )}
        </>
      )}
      {(from.length > 0 || (goesOn && to.length > 0)) && (
        <dl
          aria-label="Where it sits"
          className="tw:m-0 tw:grid tw:grid-cols-[auto_1fr] tw:items-center tw:gap-x-2 tw:gap-y-2 tw:border-t tw:border-border tw:pt-2 tw:text-xs"
        >
          <Parties label="From" parties={from} />
          {goesOn && <Parties label="To →" parties={to} />}
        </dl>
      )}
      {last !== undefined && (
        <span className="tw:text-xs tw:text-muted-foreground">
          {steps.length > 1 ? `Ran ${steps.length} times, showing the latest · ` : ''}
          {instanceLine(last, now)}
        </span>
      )}
    </div>
  )
}

export function StepCard({
  api,
  workflowId,
  runId,
  title,
  kindLabel,
  taken,
  asksApproval,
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
  lane,
  onClose,
}: StepCardProps) {
  const [wanted, setWanted] = useState<Tab>('run')
  const tab = wanted === 'activity' && !agent ? 'run' : wanted
  const last = steps[steps.length - 1]
  const working = last !== undefined && stepState(last) === 'running' && !waitsForSession(last)
  const queuedForSession = last !== undefined && waitsForSession(last)
  const agentName = agent ? (agent.agent_name ?? agent.agent_slug ?? null) : null
  const activity = useActivityCount(api, agent)
  const who: FlowLane | undefined =
    lane ??
    (agent && agentName
      ? {
          id: `agent:${agentName}`,
          label: agentName,
          subtitle: 'Agent',
          avatar: agent.agent_slug ?? agentName,
        }
      : undefined)
  return (
    <div data-avoid-pill className="tw:flex tw:flex-col tw:gap-3 tw:text-left">
      <StepCardHead
        kindLabel={kindLabel}
        status={status}
        title={title}
        lane={who}
        onClose={onClose}
      />
      <Tabs
        compact
        rootClassName="tw:gap-3"
        aria-label={`About ${title}`}
        triggers={[
          { value: 'run' as Tab, title: 'In this run' },
          ...(agent
            ? [
                {
                  value: 'activity' as Tab,
                  title:
                    activity === null ? (
                      'Activity'
                    ) : (
                      <span className="tw:inline-flex tw:items-center tw:gap-1.5">
                        Activity
                        <span className="tw:rounded-full tw:bg-muted tw:px-1.5 tw:text-xs tw:text-muted-foreground">
                          {activity}
                        </span>
                      </span>
                    ),
                  ...(activity === null ? {} : { 'aria-label': `Activity, ${activity} items` }),
                },
              ]
            : []),
          { value: 'settings' as Tab, title: 'Step settings' },
        ]}
        value={tab}
        onValueChange={(next) => setWanted(next)}
      >
        <TabsContent value="run">
          <InThisRun
            person={who?.id.startsWith('person:') === true}
            done={status.tone === 'ready'}
            steps={steps}
            title={title}
            sentBack={sentBack}
            finished={finished}
            from={from}
            to={to}
            taken={taken}
            asksApproval={asksApproval}
            waits={
              last?.waits_for && titles ? (
                <StepWaitPanel
                  api={api}
                  workflowId={workflowId}
                  runId={runId}
                  step={last}
                  titles={titles}
                  final={to.length === 0}
                />
              ) : undefined
            }
          />
        </TabsContent>
        {agent && (
          <TabsContent value="activity">
            <StepActivity
              api={api}
              agent={agent}
              working={working}
              queued={queuedForSession}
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
