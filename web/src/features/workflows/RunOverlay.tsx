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
import { ConfirmAction, Note, SidePanel, StateView } from '../../patterns'
import { MAX_FLOW_NODES, type FlowNodeSpec, type FlowStatus } from '../../patterns/flowLayout'
import { pluralize } from '../../patterns/pluralize'
import { DONE_WORD, STATUS_WORDS, type StatusTone } from '../../patterns/statusWords'
import { workflowsApi } from './api'
import {
  diagramModel,
  overlayFor,
  WORKFLOW_LANES,
  type ActionInfo,
  type DiagramInfo,
  type DiagramModel,
} from './diagram'
import { agentsListApi } from '../agents-list/api'
import { Transcript } from '../agents-list/Transcript'
import { isForbidden } from './errors'
import { notOkAnswer } from './taskAnswer'
import { RUN_KEY } from './keys'
import { computePasses, openPass, withRunStart } from './passes'
import { heldBy } from './questionHolder'
import { PassedBetweenSteps } from './PassedBetweenSteps'
import { stepTitles, summarizeSteps } from './present'
import { LaneSwitch } from './LaneSwitch'
import { runLanes, useLaneMode, viewerOf } from './runLanes'
import { approvalOf, decidedCase, isOpen, sentBackSteps, stepState } from './runs'
import { useServiceAppNames } from './ServiceJobPicker'
import { REPEAT_LABEL, repeats } from './laneGraph'
import { drawnEdges, roundOf, unrollRun } from './runUnroll'
import type { StepEdit } from './editor/DiagramEditor'
import type { StepFocus } from './RunDetail'
import { StepCard, type StepParty } from './StepCard'
import { waitRef } from './StepWaits'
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
const autoOpened: { key: string | null } = { key: null }

const PAST_APPROVAL = new Set(['claimed', 'sent', 'succeeded', 'failed', 'outcome_unknown'])
export const NO_RUN = '__no_run__'

export const isJoin = (node: Pick<FlowNodeSpec, 'id' | 'shape' | 'unit' | 'openable'>): boolean =>
  node.shape === 'pill' && node.unit !== undefined && node.unit !== node.id && !node.openable

export function overlayStatuses(
  model: DiagramModel,
  steps: readonly RunStep[],
  finished: boolean,
  invocations: readonly RunInvocation[] = [],
  sentBack: ReadonlySet<string> = sentBackSteps([...steps]),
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
    const newest = meta?.stepKey ? last.get(meta.stepKey) : undefined
    if (newest && sentBack.has(newest.id))
      statuses[node.id] = { tone: 'stopped', label: STATUS_WORDS.stopped }
    else if (
      newest &&
      meta?.outcomeWords &&
      decidedCase(newest) !== undefined &&
      statuses[node.id]?.tone === 'running'
    )
      statuses[node.id] = { tone: 'ready', label: DONE_WORD, finished: true }
    else if (
      newest &&
      stepState(newest) === 'succeeded' &&
      (meta?.gated === true || node.detail?.startsWith('Waits for ') === true) &&
      notOkAnswer(newest.output, newest.step_path) !== null
    )
      statuses[node.id] = {
        tone: 'stopped',
        label: /^reject(ed)?$/i.test(notOkAnswer(newest.output, newest.step_path) ?? '')
          ? 'Rejected'
          : 'Not OK',
        rejected: true,
      }
    else if (newest && stepState(newest) !== 'succeeded') {
      const approval = approvalOf(newest)
      if (approval && approval.outcome !== 'approved')
        statuses[node.id] = {
          tone: 'stopped',
          label: approval.outcome === 'expired' ? STATUS_WORDS.stopped : 'Refused',
          rejected: approval.outcome !== 'expired',
        }
    }
  }
  for (const node of model.nodes) {
    const meta = model.info.get(node.id)
    if (!meta?.stepKey || statuses[node.id]) continue
    statuses[node.id] = finished
      ? { tone: 'stopped', label: "Didn't run", skipped: true }
      : { tone: 'scheduled', label: STATUS_WORDS.scheduled, skipped: true }
  }
  const ran = (id: string) => {
    const status = statuses[id]
    return status !== undefined && !status.skipped
  }
  const flow = model.edges.filter((edge) => !edge.reference)
  const kids = new Map<string, string[]>()
  for (const node of model.nodes)
    if (node.parent !== undefined)
      kids.set(node.parent, [...(kids.get(node.parent) ?? []), node.id])
  const within = (
    id: string,
    test: (id: string) => boolean,
    seen: Set<string> = new Set(),
  ): boolean => {
    if (seen.has(id)) return false
    seen.add(id)
    return test(id) || (kids.get(id) ?? []).some((kid) => within(kid, test, seen))
  }
  const reached = (id: string) => within(id, ran)
  const done = (id: string) => within(id, (at) => statuses[at]?.finished === true)
  const later = (id: string): boolean => {
    const seen = new Set<string>([id])
    const queue = flow.filter((edge) => edge.from === id).map((edge) => edge.to)
    while (queue.length > 0) {
      const at = queue.shift() as string
      if (seen.has(at)) continue
      seen.add(at)
      if (reached(at)) return true
      queue.push(...flow.filter((edge) => edge.from === at).map((edge) => edge.to))
    }
    return false
  }
  const shapes = new Map(model.nodes.map((node) => [node.id, node.shape]))
  for (const node of model.nodes) {
    if (!isJoin(node) || statuses[node.id]) continue
    const outs = flow.filter((edge) => edge.from === node.id)
    const fed = flow.some((edge) => edge.to === node.id && done(edge.from))
    const last = outs.every((edge) => shapes.get(edge.to) === 'end')
    if (later(node.id) || (fed && (finished || last)))
      statuses[node.id] = { tone: 'ready', label: DONE_WORD, finished: true }
  }
  for (const node of model.nodes) {
    const tone = statuses[node.id]?.tone
    if (!model.info.get(node.id)?.outcomeWords || (tone !== 'stopped' && tone !== 'running'))
      continue
    const newest = last.get(model.info.get(node.id)?.stepKey ?? '')
    if (newest && stepState(newest) !== 'failed' && later(node.id))
      statuses[node.id] = { tone: 'ready', label: DONE_WORD, finished: true }
  }
  if (finished)
    for (const node of model.nodes) {
      if (node.shape !== 'end' || statuses[node.id]) continue
      const fed = flow.some((edge) => edge.to === node.id && statuses[edge.from]?.tone === 'ready')
      const into = node.parent ? flow.find((edge) => edge.to === node.parent) : undefined
      const decider = into ? model.info.get(into.from) : undefined
      const newest = decider?.stepKey ? last.get(decider.stepKey) : undefined
      const chosen = decidedCase(newest)
      const taken =
        chosen === undefined
          ? undefined
          : chosen === 'none'
            ? 'otherwise'
            : decider?.outcomeWords?.[String(chosen)]
      if (fed || (taken !== undefined && taken === into?.label)) {
        statuses[node.id] = { tone: 'ready', label: DONE_WORD, finished: true }
        if (node.parent && !statuses[node.parent])
          statuses[node.parent] = { tone: 'ready', label: DONE_WORD, finished: true }
      }
    }
  return statuses
}

export function takenWords(
  info: Pick<DiagramInfo, 'outcomeWords'> | undefined,
  step: Pick<RunStep, 'decision' | 'state'> | undefined,
): string | undefined {
  const words = info?.outcomeWords
  const chosen = decidedCase(step)
  if (!words || chosen === undefined) return undefined
  if (chosen === 'none') return 'No outcome matched, so the run ended here.'
  const word = words[String(chosen)]
  return word ? `Took: ${word}` : undefined
}

export const tooManyToDraw = (nodes: readonly FlowNodeSpec[]): boolean =>
  nodes.filter((node) => node.shape !== 'slot').length > MAX_FLOW_NODES

export function annotatedNodes(model: DiagramModel, steps: readonly RunStep[]): FlowNodeSpec[] {
  return model.nodes.map((node) => {
    const key = model.info.get(node.id)?.stepKey
    if (!key || model.info.get(node.id)?.gate) return node
    const mine = steps.filter((step) => step.step_path === key)
    const waiting = mine.find(
      (step) => step.waits_for?.name && step.state !== 'succeeded',
    )?.waits_for
    const named =
      waiting?.name && node.detail?.startsWith('Waits for ')
        ? { ...node, detail: `Waits for ${waiting.you ? 'you' : waiting.name}` }
        : node
    const finishedPerson =
      !waiting &&
      node.detail?.startsWith('Waits for ') &&
      mine.some((step) => step.state === 'succeeded')
    const named2 = finishedPerson ? { ...named, detail: 'Answered' } : named
    const notes = [
      mine.length > 1 ? `ran ${mine.length} times` : null,
      mine.some((step) => step.decision?.simulated === true) ? 'simulated' : null,
    ].filter(Boolean)
    return notes.length > 0
      ? { ...named2, detail: [named2.detail, ...notes].filter(Boolean).join(' · ') }
      : named2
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
  focus = null,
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
  focus?: StepFocus | null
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
  const appNames = useServiceAppNames(client, show.instance === true)
  const model = useMemo(
    () => (definition ? diagramModel(definition, { actions, appNames, openRepeats: true }) : null),
    [definition, actions, appNames],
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
  const starter =
    detail.data?.run.trigger_kind === 'schedule' ? null : (pinned?.initiator_name ?? null)
  const [laneMode, pickLaneMode] = useLaneMode()
  const shownMode = show.instance === true || beside ? 'none' : laneMode
  const laned = useMemo(
    () =>
      model && definition
        ? runLanes({
            mode: shownMode,
            model,
            definition,
            steps: rootSteps,
            agentRuns: pinned?.agent_runs,
            starter,
            viewer: viewerOf(),
            loops: 'unroll',
          })
        : null,
    [shownMode, model, definition, rootSteps, pinned?.agent_runs, starter],
  )
  const unrolled = useMemo(
    () =>
      model && laned && (laned.rows || shownMode === 'none')
        ? unrollRun({ model, graph: laned, steps: rootSteps })
        : null,
    [model, laned, rootSteps, shownMode],
  )
  const tooManyRounds = unrolled !== null && tooManyToDraw(unrolled.nodes)
  const folded = useMemo(
    () =>
      tooManyRounds && model && definition
        ? runLanes({
            mode: shownMode,
            model,
            definition,
            steps: rootSteps,
            agentRuns: pinned?.agent_runs,
            starter,
            viewer: viewerOf(),
            loops: 'back',
          })
        : null,
    [tooManyRounds, shownMode, model, definition, rootSteps, pinned?.agent_runs, starter],
  )
  const drawing = tooManyRounds ? null : unrolled
  const graph = folded ?? laned
  const sentBack = useMemo(() => sentBackSteps(rootSteps), [rootSteps])
  const statuses = useMemo(() => {
    if (!model) return undefined
    return drawing
      ? overlayStatuses(drawing.model, drawing.steps, finished, invocations, sentBack)
      : overlayStatuses(model, rootSteps, finished, invocations, sentBack)
  }, [model, drawing, rootSteps, finished, invocations, sentBack])
  const loopTimes = useMemo(() => {
    const counts = new Map<string, number>()
    if (!folded || !model) return counts
    for (const edge of folded.edges) {
      if (!edge.reference || edge.label !== REPEAT_LABEL) continue
      const key = model.info.get(edge.to)?.stepKey
      if (!key) continue
      const seen = new Set<number>()
      for (const step of rootSteps) {
        const round = roundOf(step.branch, key)
        if (round !== null) seen.add(round)
      }
      if (seen.size > 0) counts.set(edge.to, seen.size)
    }
    return counts
  }, [folded, model, rootSteps])
  const triggerKind = detail.data?.run.trigger_kind
  const nodes = useMemo(() => {
    const drawn = drawing
      ? annotatedNodes(drawing.model, drawing.steps)
      : model && folded
        ? annotatedNodes({ ...model, nodes: folded.nodes }, rootSteps)
        : model
          ? annotatedNodes(model, rootSteps)
          : []
    const counted =
      drawing || loopTimes.size === 0
        ? drawn
        : drawn.map((node) => {
            const count = loopTimes.get(node.id)
            return count
              ? { ...node, title: `${node.title} · ran ${pluralize(count, 'time')}` }
              : node
          })
    return withRunStart(counted, model?.nodes[0]?.id, { trigger_kind: triggerKind })
  }, [model, drawing, folded, rootSteps, triggerKind, loopTimes])
  const shownEdges = useMemo(() => {
    if (drawing) return drawing.edges
    if (!folded) return model?.edges ?? []
    return folded.edges.map((edge) => {
      const count =
        edge.reference && edge.label === REPEAT_LABEL ? (loopTimes.get(edge.to) ?? 0) : 0
      return count > 0 ? { ...edge, label: `ran ${pluralize(count, 'time')}` } : edge
    })
  }, [drawing, folded, model, loopTimes])
  const reached = useMemo(() => new Set(shownEdges.map((edge) => edge.to)), [shownEdges])
  const shownNodes = useMemo(
    () => nodes.filter((node) => !/~after(\W|$)/.test(node.id) || reached.has(node.id)),
    [nodes, reached],
  )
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
  const passTitles = useMemo(() => stepTitles(definition, appNames), [definition, appNames])
  const openRow = useMemo(() => {
    const id = openPass(passes, picked)
    return passes.find((pass) => pass.id === id)
  }, [passes, picked])
  const pickedEdges = useMemo(() => {
    if (!openRow) return undefined
    if (drawing) return drawnEdges(drawing, openRow.edges, openRow.from.step, openRow.to.step)
    if (!folded) return new Set(openRow.edges)
    const wanted = new Set(openRow.edges)
    return new Set(
      folded.origins.flatMap((origin, index) =>
        origin !== null && wanted.has(origin) ? [index] : [],
      ),
    )
  }, [openRow, drawing, folded])
  const showInDiagram = useCallback(
    (nodeId: string) => {
      const step = openRow?.to.nodeId === nodeId ? openRow.to.step : null
      setOpened((step && drawing?.drawnOf.get(step.id)) || nodeId)
      diagramRef.current?.scrollIntoView?.({ block: 'nearest' })
    },
    [openRow, drawing],
  )
  const focused = useRef<number | null>(null)
  useEffect(() => {
    if (!focus || focused.current === focus.at || !model) return
    const step = rootSteps.find((one) => one.id === focus.stepId)
    if (!step) return
    const nodeId =
      drawing?.drawnOf.get(step.id) ??
      model.nodes.find((node) => model.info.get(node.id)?.stepKey === step.step_path)?.id
    if (!nodeId) return
    focused.current = focus.at
    setOpened(nodeId)
    diagramRef.current?.scrollIntoView?.({ block: 'start' })
  }, [focus, model, drawing, rootSteps])
  const whoLanes = useMemo(() => {
    if (!model || !definition) return null
    const who =
      shownMode === 'who' && laned?.rows
        ? laned
        : runLanes({
            mode: 'who',
            model,
            definition,
            steps: rootSteps,
            agentRuns: pinned?.agent_runs,
            starter,
            viewer: viewerOf(),
          })
    const byId = new Map(who.lanes.map((lane) => [lane.id, lane]))
    return new Map(who.nodes.map((node) => [node.id, node.lane ? byId.get(node.lane) : undefined]))
  }, [shownMode, laned, model, definition, rootSteps, pinned?.agent_runs, starter])
  const laneOf = useCallback(
    (nodeId: string) => whoLanes?.get(drawing?.baseOf.get(nodeId) ?? nodeId),
    [whoLanes, drawing],
  )
  useEffect(() => {
    if (transcript !== null) return
    const release = () => {
      if (
        document.body.style.pointerEvents === 'none' &&
        !document.querySelector('[role="dialog"][data-state="open"]')
      )
        document.body.style.pointerEvents = ''
      for (const layer of document.querySelectorAll<HTMLElement>(
        '[role="dialog"][data-state="closed"], [data-state="closed"][data-slot*="overlay"]',
      ))
        layer.style.pointerEvents = 'none'
    }
    release()
    const frame = requestAnimationFrame(release)
    const watch = new MutationObserver(release)
    watch.observe(document.body, { attributes: true, attributeFilter: ['style'], childList: true })
    const stop = window.setTimeout(() => watch.disconnect(), 1500)
    return () => {
      cancelAnimationFrame(frame)
      window.clearTimeout(stop)
      watch.disconnect()
    }
  }, [transcript])
  const [closing, setClosing] = useState(false)
  const unsaved = stepEdit?.dirty === true
  const closeCard = useCallback(() => {
    if (transcript !== null) return
    if (unsaved) setClosing(true)
    else setOpened(null)
  }, [transcript, unsaved])

  const drawn = model && statuses
  const base = opened ? (drawing?.baseOf.get(opened) ?? opened) : null
  const info = base ? model?.info.get(base) : undefined
  const mine =
    drawing && opened
      ? (drawing.stepsOf.get(opened) ?? [])
      : info?.stepKey
        ? rootSteps.filter((step) => step.step_path === info.stepKey)
        : []
  const node = opened ? nodes.find((n) => n.id === opened) : undefined
  const origins = info?.stepKey ? (pinned?.field_origins?.[info.stepKey] ?? []) : []
  const does = info ? described.find((entry) => entry.path === info.path) : undefined
  const edgeParties = (side: 'from' | 'to', nodeId: string): StepParty[] => {
    const other = side === 'from' ? 'to' : 'from'
    const seen = new Set<string>()
    const out: StepParty[] = []
    const visited = new Set<string>([nodeId])
    const walk = (at: string) => {
      for (const edge of shownEdges) {
        if (edge.reference || edge[other] !== at) continue
        const near = nodes.find((n) => n.id === edge[side])
        if (!near || visited.has(near.id)) continue
        visited.add(near.id)
        if (isJoin(near)) {
          walk(near.id)
          continue
        }
        if (!near.title || seen.has(near.title)) continue
        seen.add(near.title)
        out.push({ title: near.title, lane: laneOf(near.id) })
      }
    }
    walk(nodeId)
    return out
  }
  const last = mine[mine.length - 1]
  const stepKey = info?.stepKey
  const baseNode = base ? model?.nodes.find((n) => n.id === base) : undefined
  const isRepeat =
    (node?.shape === 'group' && node.glyph === 'repeat') ||
    (baseNode !== undefined && repeats(baseNode))
  const repeatStatus = (): { tone: StatusTone; label: string } | undefined => {
    if (!isRepeat || !opened) return undefined
    const inside = nodes.filter((n) => n.parent === opened).map((n) => statuses?.[n.id])
    if (inside.length === 0) return undefined
    const pick = (tone: StatusTone) => inside.find((st) => st?.tone === tone)
    const loud = pick('needs-you') ?? pick('failed') ?? pick('running')
    if (loud) return { tone: loud.tone, label: loud.label }
    const finishedInside = inside.length > 0 && inside.every((st) => st?.finished === true)
    return finishedInside
      ? { tone: 'ready', label: DONE_WORD }
      : { tone: 'stopped', label: STATUS_WORDS.stopped }
  }
  const repeatRounds = (): string | undefined => {
    if (!isRepeat || !stepKey) return undefined
    const seen = new Set<number>()
    let items = false
    for (const step of rootSteps) {
      const round = roundOf(step.branch, stepKey)
      if (round === null) continue
      seen.add(round)
      if (step.branch.includes(`${stepKey}[`)) items = true
    }
    if (seen.size === 0) return 'It did not repeat yet.'
    return `Ran ${pluralize(seen.size, items ? 'item' : 'round')}.`
  }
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
              title={node.title}
              kindLabel={
                node.kindLabel ??
                (isRepeat ? 'Repeat step' : info.outcomes ? 'Decision' : undefined)
              }
              taken={repeatRounds() ?? takenWords(info, last)}
              asksApproval={info.gated === true || info.gate === true}
              status={
                repeatStatus() ??
                statuses[opened] ?? { tone: 'stopped', label: STATUS_WORDS.stopped }
              }
              steps={mine}
              sentBack={last !== undefined && sentBack.has(last.id)}
              finished={finished}
              agent={last ? pinned?.agent_runs?.[last.id] : undefined}
              from={edgeParties('from', opened)}
              to={edgeParties('to', opened)}
              lane={heldBy(laneOf(opened), last)}
              onClose={closeCard}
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

  const waitingId = drawn
    ? Object.keys(statuses).find((key) => statuses[key]?.tone === 'needs-you')
    : undefined
  const viewerWait = rootSteps.find((step) => step.waits_for?.you)
  const waitKey =
    runId && waitingId ? `${runId}:${(viewerWait && waitRef(viewerWait)) ?? waitingId}` : null
  useEffect(() => {
    if (!waitKey || !waitingId || autoOpened.key === waitKey) return
    autoOpened.key = waitKey
    setOpened(waitingId)
  }, [waitKey, waitingId])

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
      {drawn && tooManyRounds && (
        <Note tone="neutral">
          This run has too many rounds to draw one by one, so each loop is drawn once with how many
          times it ran.
        </Note>
      )}
      {runId === null && idle !== undefined ? (
        idle
      ) : (
        <div ref={diagramRef} className="scroll-anchor">
          <Suspense fallback={<StateView state="loading" message="Drawing the workflow…" />}>
            <FlowDiagram
              label="Workflow diagram"
              nodes={drawn ? shownNodes : plain.nodes}
              edges={drawn ? shownEdges : plain.edges}
              lanes={
                show.instance === true
                  ? undefined
                  : drawn && graph?.rows
                    ? graph.lanes
                    : WORKFLOW_LANES
              }
              laneRows={drawn ? graph?.rows === true : false}
              legendSlot={
                drawn && show.instance !== true && !beside ? (
                  <LaneSwitch mode={laneMode} onPick={pickLaneMode} />
                ) : undefined
              }
              wrap
              stack={beside}
              compact={Boolean(drawn)}
              statuses={drawn ? statuses : undefined}
              selectedId={drawn ? opened : plainSelected}
              selectedCard={card}
              startAt={waitingId}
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
          rootId={rootId}
          rows={passes}
          steps={rootSteps}
          titles={passTitles}
          picked={picked}
          onPick={setPicked}
          onShow={showInDiagram}
          laneOf={laneOf}
          finished={finished}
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
