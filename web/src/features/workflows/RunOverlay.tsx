import { Label, Select } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useRouterState } from '@tanstack/react-router'
import {
  Fragment,
  lazy,
  Suspense,
  useCallback,
  useEffect,
  useId,
  useMemo,
  useState,
  type ReactNode,
} from 'react'
import type { ApiClient } from '../../api/client'
import {
  AppLink,
  CodeBlock,
  dateTime,
  FactList,
  Note,
  ResourceChip,
  SidePanel,
  SidePanelSection,
  StateView,
  StatusMark,
  type Fact,
} from '../../patterns'
import type { FlowNodeSpec, FlowStatus } from '../../patterns/flowLayout'
import { durationText } from '../../patterns/moment'
import { STATUS_WORDS } from '../../patterns/statusWords'
import { workflowsApi } from './api'
import {
  diagramModel,
  overlayFor,
  WORKFLOW_LANES,
  type ActionInfo,
  type DiagramModel,
} from './diagram'
import { isForbidden, isRefused } from './errors'
import { HeldHint } from './HeldHint'
import { NEWEST_RUN_KEY, RUN_KEY } from './keys'
import {
  fieldOriginFacts,
  ORIGINS_LABEL,
  stepTitles,
  summarizeSteps,
  type StepDetail,
  type StepTitles,
} from './present'
import { isOpen, modeLabel, runMark, stepMark, stepName, stepPathText } from './runs'
import type { Definition, RunInvocation, RunStep, WorkflowRunDetail, WorkflowShow } from './types'
import { useNow } from './useNow'
import { RUNS_POLL_MS, useRuns } from './useRuns'

const FlowDiagram = lazy(() =>
  import('../../patterns/FlowDiagram').then((module) => ({ default: module.FlowDiagram })),
)

const POLL_MS = 4000
const PAST_APPROVAL = new Set(['claimed', 'sent', 'succeeded', 'failed', 'outcome_unknown'])
const PICKER_RUNS = 5
export const NO_RUN = '__no_run__'

export function overlayStatuses(
  model: DiagramModel,
  steps: readonly RunStep[],
  finished: boolean,
  invocations: readonly RunInvocation[] = [],
): Record<string, FlowStatus> {
  const last = new Map<string, RunStep>()
  for (const step of steps) last.set(step.step_path, step)
  const approved = new Set(
    invocations
      .filter((invocation) => PAST_APPROVAL.has(invocation.state))
      .map((invocation) => invocation.step_run_id),
  )
  const statuses: Record<string, FlowStatus> = overlayFor(
    model,
    [...last.values()].map((step) => ({ ...step, approved: approved.has(step.id) })),
  )
  for (const node of model.nodes) {
    const meta = model.info.get(node.id)
    if (!meta?.stepKey || statuses[node.id]) continue
    statuses[node.id] = finished
      ? { tone: 'stopped', label: "Didn't run", skipped: true }
      : { tone: 'scheduled', label: STATUS_WORDS.scheduled, skipped: true }
  }
  return statuses
}

export function annotatedNodes(model: DiagramModel, steps: readonly RunStep[]): FlowNodeSpec[] {
  return model.nodes.map((node) => {
    const key = model.info.get(node.id)?.stepKey
    if (!key || model.info.get(node.id)?.gate) return node
    const mine = steps.filter((step) => step.step_path === key)
    const notes = [
      mine.length > 1 ? `ran ${mine.length} times` : null,
      mine.some((step) => step.decision?.simulated === true) ? 'simulated' : null,
    ].filter(Boolean)
    return notes.length > 0
      ? { ...node, detail: [node.detail, ...notes].filter(Boolean).join(' · ') }
      : node
  })
}

export function CollectionName({ api, id }: { api: ApiClient; id: string }) {
  const client = useMemo(() => workflowsApi(api), [api])
  const named = useQuery({
    queryKey: ['collections', id, 'name'],
    queryFn: () => client.collectionName(id),
    retry: (count, error) => !isRefused(error) && count < 2,
    staleTime: 60_000,
  })
  if (named.isPending || (named.isError && !isRefused(named.error)))
    return <ResourceChip kind="collection" name="Collection" size="sm" title={id} />
  if (named.isError || !named.data)
    return (
      <ResourceChip
        kind="collection"
        name="A collection you can't open"
        size="sm"
        state="pending"
        title={id}
      />
    )
  return <ResourceChip kind="collection" name={named.data} size="sm" title={id} />
}

export function stepFacts(
  does: { text: string; details: StepDetail[] } | undefined,
  api: ApiClient,
): Fact[] {
  if (!does) return [{ label: 'What it does', value: '—' }]
  return [
    { label: 'What it does', value: does.text },
    ...does.details.map((detail) => ({
      label: detail.label,
      value: detail.code ? (
        <CodeBlock code={detail.text} label={detail.label} wrap />
      ) : detail.collection ? (
        <CollectionName api={api} id={detail.collection} />
      ) : detail.lines ? (
        detail.lines.map((line, index) => (
          <Fragment key={line}>
            {index > 0 && <br />}
            {line}
          </Fragment>
        ))
      ) : (
        detail.text
      ),
    })),
  ]
}

function instanceFacts(steps: readonly RunStep[], now: Date, titles: StepTitles): Fact[] {
  return steps.map((step) => {
    const started = step.started_at ? new Date(step.started_at).getTime() : null
    const finished = step.finished_at ? new Date(step.finished_at).getTime() : null
    const notes = [
      step.attempts > 0 ? `attempt ${step.attempts} of ${step.max_attempts}` : null,
      step.started_at ? `started ${dateTime(step.started_at, now)}` : 'not started',
      started !== null && finished !== null ? `took ${durationText(finished - started)}` : null,
    ].filter(Boolean)
    return {
      label: stepName(step, titles),
      title: stepPathText(step),
      value: (
        <>
          <StatusMark {...stepMark(step)} quiet /> {notes.join(' · ')}
        </>
      ),
    }
  })
}

export function RunOverlayDiagram({
  api,
  show,
  version,
  plain,
  plainSelected,
  onPlainOpen,
  onShowVersion,
  chosen,
  onChoose,
  idle,
  pickNewest = true,
  locked = false,
  actions,
}: {
  api: ApiClient
  show: WorkflowShow
  version: number
  plain: DiagramModel
  plainSelected: string | null
  onPlainOpen: (id: string) => void
  onShowVersion: (version: number) => void
  chosen: string | null
  onChoose: (run: string | null) => void
  idle?: ReactNode
  pickNewest?: boolean
  locked?: boolean
  actions?: ReadonlyMap<string, ActionInfo>
}) {
  const client = useMemo(() => workflowsApi(api), [api])
  const id = show.artifact_id
  const selectId = useId()
  const lockedId = useId()
  const now = useNow()
  const search = useRouterState({ select: (state) => state.location.search }) as Record<
    string,
    unknown
  >
  const fromUrl = typeof search.run === 'string' && search.run !== '' ? search.run : null
  const [forbidden, setForbidden] = useState<ReadonlySet<string>>(() => new Set())
  const [opened, setOpened] = useState<string | null>(null)
  const runs = useRuns(client, id, show.can_manage === true)
  const loaded = runs.data?.rows
  const rows = useMemo(() => (runs.isError ? [] : (loaded ?? [])), [runs.isError, loaded])
  const newestOfVersion = useQuery({
    queryKey: NEWEST_RUN_KEY(id, version),
    queryFn: () => client.newestRunOfVersion(id, version),
    enabled: show.can_manage === true && pickNewest,
    retry: false,
    refetchInterval: RUNS_POLL_MS,
  })
  const defaultRun = !pickNewest || newestOfVersion.isError ? null : (newestOfVersion.data ?? null)
  const runId =
    chosen === NO_RUN
      ? null
      : (chosen ??
        (fromUrl !== null && !forbidden.has(fromUrl) ? fromUrl : null) ??
        (defaultRun && !forbidden.has(defaultRun.id) ? defaultRun.id : null))
  const detail = useQuery({
    queryKey: runId ? RUN_KEY(id, runId) : ['workflows', id, 'run', 'none'],
    queryFn: () => client.run(runId as string),
    enabled: runId !== null,
    retry: false,
    refetchInterval: (state) => {
      if (state.state.status === 'error') return false
      const data = state.state.data as WorkflowRunDetail | undefined
      return data && isOpen(data.run) ? POLL_MS : false
    },
  })
  const shown = detail.isError ? undefined : detail.data?.run
  const pickerRows = useMemo(() => {
    const newest = rows.slice(0, PICKER_RUNS)
    if (!runId || !shown || shown.id !== runId || newest.some((run) => run.id === runId))
      return newest
    return [...newest.slice(0, PICKER_RUNS - 1), shown]
  }, [rows, runId, shown])
  useEffect(() => {
    if (chosen === null && runId !== null && detail.isError && isForbidden(detail.error))
      setForbidden((seen) => (seen.has(runId) ? seen : new Set(seen).add(runId)))
  }, [chosen, runId, detail.isError, detail.error])
  const pinned =
    !detail.isError && detail.data && !detail.data.reduced ? detail.data.console : undefined
  const definition = pinned?.definition as Definition | null | undefined
  const model = useMemo(
    () => (definition ? diagramModel(definition, { actions }) : null),
    [definition, actions],
  )
  const steps = useMemo(
    () => (detail.isError ? [] : ((detail.data?.steps ?? []) as unknown as RunStep[])),
    [detail.isError, detail.data?.steps],
  )
  const rootId = detail.data?.run.id
  const rootSteps = useMemo(() => steps.filter((step) => step.run_id === rootId), [steps, rootId])
  const finished = detail.data ? !isOpen(detail.data.run) : false
  const invocations = useMemo(
    () => (detail.isError ? [] : ((detail.data?.invocations ?? []) as unknown as RunInvocation[])),
    [detail.isError, detail.data?.invocations],
  )
  const statuses = useMemo(
    () => (model ? overlayStatuses(model, rootSteps, finished, invocations) : undefined),
    [model, rootSteps, finished, invocations],
  )
  const nodes = useMemo(() => (model ? annotatedNodes(model, rootSteps) : []), [model, rootSteps])
  const titles = useMemo(() => stepTitles(definition), [definition])
  const described = useMemo(
    () =>
      definition
        ? summarizeSteps(definition, {
            actionTitles: new Map(
              [...(actions ?? [])].map(([name, action]) => [name, action.title]),
            ),
          })
        : [],
    [definition, actions],
  )
  const open = useCallback((nodeId: string) => setOpened(nodeId), [])

  const drawn = model && statuses
  const info = opened ? model?.info.get(opened) : undefined
  const mine = info?.stepKey ? rootSteps.filter((step) => step.step_path === info.stepKey) : []
  const node = opened ? model?.nodes.find((n) => n.id === opened) : undefined
  const origins = info?.stepKey ? (pinned?.field_origins?.[info.stepKey] ?? []) : []
  const does = info ? described.find((entry) => entry.path === info.path) : undefined

  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      {show.can_manage === true && pickerRows.length > 0 && (
        <div className="tw:flex tw:flex-col tw:gap-1">
          <Label htmlFor={selectId}>Run shown</Label>
          <Select
            id={selectId}
            items={[
              { value: NO_RUN, label: 'No run' },
              ...pickerRows.map((run) => ({
                value: run.id,
                label: `${modeLabel(run)} · ${dateTime(run.started_at ?? run.created_at, now)} · ${runMark(run).label}`,
              })),
            ]}
            value={runId ?? NO_RUN}
            disabled={locked}
            aria-describedby={locked ? lockedId : undefined}
            onValueChange={(value) => {
              onChoose(value)
              setOpened(null)
            }}
          />
          {locked && <HeldHint id={lockedId}>Save or cancel your changes to show a run.</HeldHint>}
          {pinned?.definition_version != null && pinned.definition_version !== version && (
            <Note
              tone="warn"
              action={{
                label: `Show version ${pinned.definition_version}`,
                onClick: () => onShowVersion(pinned.definition_version as number),
              }}
            >
              {`This run used version ${pinned.definition_version}, so the diagram is drawn from it. The goal and steps above and below are for version ${version}.`}
            </Note>
          )}
          {pinned?.definition_version != null && (
            <FactList
              layout="properties"
              label="Version drawn"
              facts={[
                {
                  label: 'Drawn from',
                  value:
                    pinned.definition_version === version
                      ? `Version ${pinned.definition_version}, the version this run used`
                      : `Version ${pinned.definition_version}, the version this run used, not the selected version ${version}`,
                },
              ]}
            />
          )}
        </div>
      )}
      {runId === null && idle !== undefined ? (
        idle
      ) : (
        <Suspense fallback={<StateView state="loading" message="Drawing the workflow…" />}>
          <FlowDiagram
            label="Workflow diagram"
            nodes={drawn ? nodes : plain.nodes}
            edges={drawn ? model.edges : plain.edges}
            lanes={show.instance === true ? undefined : WORKFLOW_LANES}
            wrap
            statuses={drawn ? statuses : undefined}
            selectedId={drawn ? opened : plainSelected}
            onOpen={drawn ? open : onPlainOpen}
          />
        </Suspense>
      )}
      <SidePanel
        open={opened !== null && info !== undefined}
        onOpenChange={(next) => {
          if (!next) setOpened(null)
        }}
        title={node?.title ?? 'Step'}
        subtitle={runId ? 'In the selected run' : undefined}
        closeLabel="Close step"
      >
        <div className="tw:flex tw:flex-col tw:gap-4">
          <FactList layout="properties" label="What this step does" facts={stepFacts(does, api)} />
          {origins.length > 0 && (
            <SidePanelSection title={ORIGINS_LABEL}>
              <FactList
                layout="properties"
                label={ORIGINS_LABEL}
                facts={fieldOriginFacts(origins)}
              />
            </SidePanelSection>
          )}
          {mine.length === 0 ? (
            <StateView
              state="empty"
              message={
                finished
                  ? "This step didn't run in this run."
                  : "This step hasn't run yet in this run."
              }
            />
          ) : (
            <FactList
              layout="properties"
              label="Its instances"
              facts={instanceFacts(mine, now, titles)}
            />
          )}
          {runId && (
            <AppLink
              href={`/workflows/${encodeURIComponent(id)}?tab=runs&run=${encodeURIComponent(runId)}`}
            >
              Open this run
            </AppLink>
          )}
        </div>
      </SidePanel>
    </div>
  )
}
