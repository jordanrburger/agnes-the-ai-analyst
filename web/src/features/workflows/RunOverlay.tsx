import { useQuery } from '@tanstack/react-query'
import { useRouterState } from '@tanstack/react-router'
import {
  lazy,
  Suspense,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react'
import type { ApiClient } from '../../api/client'
import { readBootstrap } from '../../bootstrap'
import { ConfirmAction, Note, Segmented, SidePanel, StateView } from '../../patterns'
import type { FlowNodeSpec, FlowStatus } from '../../patterns/flowLayout'
import { STATUS_WORDS } from '../../patterns/statusWords'
import { workflowsApi } from './api'
import {
  diagramModel,
  overlayFor,
  WORKFLOW_LANES,
  type ActionInfo,
  type DiagramModel,
} from './diagram'
import { agentsListApi } from '../agents-list/api'
import { Transcript } from '../agents-list/Transcript'
import { isForbidden } from './errors'
import { RUN_KEY } from './keys'
import { computePasses, openPass } from './passes'
import { PassedBetweenSteps } from './PassedBetweenSteps'
import { stepTitles, summarizeSteps } from './present'
import { runLanes, useLaneMode, type LaneMode } from './runLanes'
import { isOpen, sentBackSteps } from './runs'
import type { StepEdit } from './editor/DiagramEditor'
import { StepCard } from './StepCard'
import type {
  AgentRunRef,
  Definition,
  RunInvocation,
  RunStep,
  WorkflowRunDetail,
  WorkflowShow,
} from './types'
import { useDesignerBeside } from './WorkflowDesigner'

const FlowDiagram = lazy(() =>
  import('../../patterns/FlowDiagram').then((module) => ({ default: module.FlowDiagram })),
)

const POLL_MS = 4000

function viewerOf(): { name: string | null; email: string | null } | undefined {
  try {
    const user = readBootstrap().user
    return { name: user.name, email: user.email }
  } catch {
    return undefined
  }
}
const PAST_APPROVAL = new Set(['claimed', 'sent', 'succeeded', 'failed', 'outcome_unknown'])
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

export function RunOverlayDiagram({
  api,
  show,
  version,
  plain,
  plainSelected,
  onPlainOpen,
  onShowVersion,
  chosen,
  idle,
  actions,
  changeStep,
  stepEdit,
  editReason,
  versionNote = true,
}: {
  api: ApiClient
  show: WorkflowShow
  version: number
  plain: DiagramModel
  plainSelected: string | null
  onPlainOpen: (id: string) => void
  onShowVersion: (version: number) => void
  chosen: string | null
  idle?: ReactNode
  actions?: ReadonlyMap<string, ActionInfo>
  changeStep?: { has: (stepKey: string) => boolean; open: (stepKey: string) => void }
  stepEdit?: StepEdit
  editReason?: string | null
  versionNote?: boolean
}) {
  const beside = useDesignerBeside()
  const client = useMemo(() => workflowsApi(api), [api])
  const id = show.artifact_id
  const search = useRouterState({ select: (state) => state.location.search }) as Record<
    string,
    unknown
  >
  const fromUrl = typeof search.run === 'string' && search.run !== '' ? search.run : null
  const [forbidden, setForbidden] = useState<ReadonlySet<string>>(() => new Set())
  const [opened, setOpened] = useState<string | null>(null)
  const [transcript, setTranscript] = useState<AgentRunRef | null>(null)
  const agentsClient = useMemo(() => agentsListApi(api), [api])
  const runId =
    chosen === NO_RUN
      ? null
      : (chosen ?? (fromUrl !== null && !forbidden.has(fromUrl) ? fromUrl : null))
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
  const [picked, setPicked] = useState<string | null | undefined>(undefined)
  const diagramRef = useRef<HTMLDivElement>(null)
  useEffect(() => {
    setOpened(null)
    setPicked(undefined)
  }, [runId])
  const passes = useMemo(
    () =>
      model && definition && detail.data
        ? computePasses({
            model,
            definition,
            steps: rootSteps,
            run: {
              trigger_kind: detail.data.run.trigger_kind,
              initiator_name: pinned?.initiator_name,
              started_at: detail.data.run.started_at,
              created_at: detail.data.run.created_at,
            },
            agentRuns: pinned?.agent_runs,
          })
        : [],
    [model, definition, detail.data, rootSteps, pinned?.initiator_name, pinned?.agent_runs],
  )
  const passTitles = useMemo(() => stepTitles(definition), [definition])
  const pickedEdges = useMemo(() => {
    const id = openPass(passes, picked)
    const row = passes.find((pass) => pass.id === id)
    return row ? new Set(row.edges) : undefined
  }, [passes, picked])
  const showInDiagram = useCallback((nodeId: string) => {
    setOpened(nodeId)
    diagramRef.current?.scrollIntoView?.({ block: 'nearest' })
  }, [])
  const [laneMode, pickLaneMode] = useLaneMode()
  const laned = useMemo(
    () =>
      model && definition
        ? runLanes({
            mode: laneMode,
            model: { ...model, nodes },
            definition,
            steps: rootSteps,
            agentRuns: pinned?.agent_runs,
            starter: pinned?.initiator_name,
            viewer: viewerOf(),
          })
        : null,
    [laneMode, model, nodes, definition, rootSteps, pinned?.agent_runs, pinned?.initiator_name],
  )
  const whoLanes = useMemo(() => {
    if (!model || !definition) return null
    const who =
      laneMode === 'who' && laned
        ? laned
        : runLanes({
            mode: 'who',
            model: { ...model, nodes },
            definition,
            steps: rootSteps,
            agentRuns: pinned?.agent_runs,
            starter: pinned?.initiator_name,
            viewer: viewerOf(),
          })
    if (!who.rows) return null
    const byId = new Map(who.lanes.map((lane) => [lane.id, lane]))
    return new Map(who.nodes.map((node) => [node.id, node.lane ? byId.get(node.lane) : undefined]))
  }, [
    laneMode,
    laned,
    model,
    nodes,
    definition,
    rootSteps,
    pinned?.agent_runs,
    pinned?.initiator_name,
  ])
  const laneOf = useCallback((nodeId: string) => whoLanes?.get(nodeId), [whoLanes])
  const [closing, setClosing] = useState(false)
  const unsaved = stepEdit?.dirty === true
  const closeCard = useCallback(() => {
    if (transcript !== null) return
    if (unsaved) setClosing(true)
    else setOpened(null)
  }, [transcript, unsaved])

  const drawn = model && statuses
  const info = opened ? model?.info.get(opened) : undefined
  const mine = info?.stepKey ? rootSteps.filter((step) => step.step_path === info.stepKey) : []
  const node = opened ? model?.nodes.find((n) => n.id === opened) : undefined
  const origins = info?.stepKey ? (pinned?.field_origins?.[info.stepKey] ?? []) : []
  const does = info ? described.find((entry) => entry.path === info.path) : undefined
  const sentBack = useMemo(() => sentBackSteps(rootSteps), [rootSteps])
  const edgeTitles = (side: 'from' | 'to', nodeId: string): string[] => {
    const other = side === 'from' ? 'to' : 'from'
    const names = (model?.edges ?? [])
      .filter((edge) => !edge.reference && edge[other] === nodeId)
      .map((edge) => model?.nodes.find((n) => n.id === edge[side])?.title)
      .filter((title): title is string => title !== undefined && title !== '')
    return [...new Set(names)]
  }
  const last = mine[mine.length - 1]
  const stepKey = info?.stepKey
  const card =
    drawn && runId && opened && info && node
      ? {
          label: `${node.title}, in the selected run`,
          onClose: closeCard,
          render: () => (
            <StepCard
              key={opened}
              api={api}
              workflowId={id}
              runId={runId}
              instance={show.instance}
              title={node.title}
              kindLabel={node.kindLabel}
              status={statuses[opened] ?? { tone: 'stopped', label: STATUS_WORDS.stopped }}
              steps={mine}
              sentBack={last !== undefined && sentBack.has(last.id)}
              finished={finished}
              agent={last ? pinned?.agent_runs?.[last.id] : undefined}
              from={edgeTitles('from', opened)}
              to={edgeTitles('to', opened)}
              does={does}
              origins={origins}
              stepKey={stepKey}
              edit={stepEdit}
              editReason={editReason}
              runVersion={pinned?.definition_version ?? version}
              onChange={
                stepKey && changeStep?.has(stepKey) ? () => changeStep.open(stepKey) : undefined
              }
              onOpenTranscript={setTranscript}
              titles={passTitles}
            />
          ),
        }
      : undefined

  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      {versionNote &&
        pinned?.definition_version != null &&
        pinned.definition_version !== version && (
          <Note
            tone="warn"
            action={{
              label: `Show version ${pinned.definition_version}`,
              onClick: () => onShowVersion(pinned.definition_version as number),
            }}
          >
            {`This run used version ${pinned.definition_version}, so the diagram is drawn from it.`}
          </Note>
        )}
      {runId === null && idle !== undefined ? (
        idle
      ) : (
        <div ref={diagramRef} className="tw:scroll-mt-24">
          <Suspense fallback={<StateView state="loading" message="Drawing the workflow…" />}>
            <FlowDiagram
              label="Workflow diagram"
              nodes={drawn ? (laned?.nodes ?? nodes) : plain.nodes}
              edges={drawn ? model.edges : plain.edges}
              lanes={
                show.instance === true
                  ? undefined
                  : drawn && laned?.rows
                    ? laned.lanes
                    : WORKFLOW_LANES
              }
              laneRows={drawn ? laned?.rows === true : false}
              legendSlot={
                drawn && show.instance !== true ? (
                  <LaneSwitch
                    mode={laneMode}
                    onPick={pickLaneMode}
                    unsupported={laneMode !== 'none' && laned?.rows === false}
                  />
                ) : undefined
              }
              wrap
              stack={beside}
              compact={Boolean(drawn)}
              statuses={drawn ? statuses : undefined}
              selectedId={drawn ? opened : plainSelected}
              selectedCard={card}
              onBackgroundClick={drawn && opened ? closeCard : undefined}
              onOpen={drawn ? open : onPlainOpen}
              highlightedEdges={drawn ? pickedEdges : undefined}
            />
          </Suspense>
        </div>
      )}
      {drawn && runId && (
        <PassedBetweenSteps
          api={api}
          workflowId={id}
          runId={runId}
          rootId={rootId}
          rows={passes}
          steps={rootSteps}
          titles={passTitles}
          picked={picked}
          onPick={setPicked}
          onShow={showInDiagram}
          laneOf={laneOf}
        />
      )}
      <ConfirmAction
        open={closing}
        title="Discard your unsaved changes?"
        body="Your changes to this step are not saved and will be lost."
        confirmLabel="Discard changes"
        cancelLabel="Keep editing"
        busy={false}
        tone="danger"
        onCancel={() => setClosing(false)}
        onConfirm={() => {
          setClosing(false)
          stepEdit?.discardNow()
          setOpened(null)
        }}
      />
      <SidePanel
        open={transcript !== null}
        onOpenChange={(next) => {
          if (!next) setTranscript(null)
        }}
        title="What the agent did"
        subtitle={transcript?.agent_name ?? transcript?.agent_slug ?? undefined}
        closeLabel="Close transcript"
      >
        {transcript && (
          <Transcript
            client={agentsClient}
            slug={transcript.agent_id}
            runId={transcript.agent_run_id}
          />
        )}
      </SidePanel>
    </div>
  )
}

function LaneSwitch({
  mode,
  onPick,
  unsupported,
}: {
  mode: LaneMode
  onPick: (mode: LaneMode) => void
  unsupported: boolean
}) {
  return (
    <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
      <span className="tw:text-xs tw:text-muted-foreground" aria-hidden>
        Lanes
      </span>
      <Segmented
        type="single"
        size="small"
        aria-label="Lanes"
        value={mode}
        onValueChange={(next: string) => next && onPick(next as LaneMode)}
      >
        <Segmented.Item value="who">By who</Segmented.Item>
        <Segmented.Item value="kind">By kind</Segmented.Item>
        <Segmented.Item value="none">No lanes</Segmented.Item>
      </Segmented>
      {unsupported && (
        <span className="tw:text-xs tw:text-muted-foreground">
          Lanes are not drawn for workflows with loops or branches yet.
        </span>
      )}
    </div>
  )
}
