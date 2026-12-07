import { Button } from '@keboola/design'
import { cancelNeedsAsk } from './discardAsk'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useRouter, useRouterState } from '@tanstack/react-router'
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
import type { ApiClient } from '../../../api/client'
import {
  ConfirmAction,
  Note,
  StateView,
  StatusMark,
  byUrgency,
  pluralize,
  pluralWord,
  type NoteItem,
} from '../../../patterns'
import { useFormSections } from '../../../patterns/FormPage'
import { LeaveGuard, type GuardedLocation } from '../../../patterns/leaveGuard'
import { PaneHostContext } from '../../../patterns/PaneHost'
import { toast } from '../../../patterns/toast'
import { useElementWidth } from '../../../patterns/useElementWidth'
import { workflowsApi } from '../api'
import { refusalOf, savedText, type EditStart } from '../DefinitionEditor'
import { definitionProblems, staleBaseHead } from '../definitionCheck'
import type { DesignerAbout, DesignerDock } from '../DesignerBubble'
import { diagramModel, WORKFLOW_LANES, type ActionInfo } from '../diagram'
import { workflowError } from '../errors'
import { ALL_OF, DSL_KEY, LIST_KEY, READINESS_ALL, READINESS_KEY, SHOW_KEY } from '../keys'
import { APP_JOB, isObj, str } from '../present'
import { useAppJobChoices, useServiceAppNames } from '../ServiceJobPicker'
import { useConnectionTools, useProviderConnections } from './useConnectionTools'
import type { Definition, EditorField, WorkflowShow } from '../types'
import { useBindingEditor } from './BindingsSection'
import { useAgentDataChoices } from './agentData'
import { EditBar, type EditBarFold } from './EditBar'
import { contractMap, destinationChanged, stepsOf, titleOf } from './ops'
import { agentToolProviders, toolGaps, toolIssues, unboundProviders } from './agentTools'
import { notYetTouched, placeIssues, problemMarks, sentence, settingsIssue } from './problems'
import { SaveVersionDialog } from './SaveVersionDialog'
import { readinessByStep, withReadinessMarks } from './readinessMarks'
import { StepFields } from './StepFields'
import { StepPanel, stepKindWords, targetKey, type PanelTarget } from './StepPanel'
import { DesignStepCard } from './DesignStepCard'
import { CardSave } from '../StepSettingsTab'
import { headingOf } from './StepFields'
import { LaneSwitch } from '../LaneSwitch'
import { AGENT_NAMES_KEY, agentNames, runLanes, useLaneMode, viewerOf } from '../runLanes'
import { AGENT_ANSWERS_KEY, agentAnswerCosts } from './stepBudget'
import { useStructure } from './StructureSection'
import { useDesignerBridge, type DesignerBridge } from './useDesignerBridge'
import { useBoundNames } from '../boundNames'
import { useReportWorkingCopy } from '../workingCopy'
import { useWorkflowEditor, type EditorStart } from './useWorkflowEditor'
import { useYamlHandover } from './YamlView'
import { useDesignerBeside, useDesignerCover } from '../WorkflowDesigner'

const FlowDiagram = lazy(() =>
  import('../../../patterns/FlowDiagram').then((module) => ({ default: module.FlowDiagram })),
)

const DIRTY_ID = 'workflow-diagram-editor'
const EDITED_THIS_VISIT = new Set<string>()
const EDITOR_TABS = new Set([undefined, 'diagram', 'runs'])

function sameWorkflowEditor(current: GuardedLocation, next: GuardedLocation): boolean {
  const tab = (next.search as Record<string, unknown>).tab
  return current.pathname === next.pathname && EDITOR_TABS.has(tab as string | undefined)
}
const WIDE_MIN = 900
const FULL_ROW_MIN = 560
const SHORT_ROW_MIN = 360
const PANEL_COVER = 416
const CANVAS_MIN = 520
const PANEL_CANVAS_CHROME = 200
const PANEL_CANVAS_MIN = 640

function foldAt(width: number): EditBarFold {
  if (width === 0 || width >= FULL_ROW_MIN) return 'none'
  return width >= SHORT_ROW_MIN ? 'yaml' : 'all'
}

function useViewportHeight(): number {
  const [height, setHeight] = useState(() =>
    typeof window === 'undefined' ? 0 : window.innerHeight,
  )
  useEffect(() => {
    const measure = () => setHeight(window.innerHeight)
    window.addEventListener('resize', measure)
    return () => window.removeEventListener('resize', measure)
  }, [])
  return height
}

function headOf(show: WorkflowShow): number | null {
  return show.versions[0]?.version_number ?? show.version?.version_number ?? null
}

export interface ShownVersion {
  version: number
  definition: Definition
}

export interface EditingHeader {
  title: string
  badges?: ReactNode
  description: string
  actions?: ReactNode
}

export interface DiagramEditorView {
  frame: (node: HTMLDivElement | null) => void
  live: boolean
  dirty: boolean
  definition: Definition | undefined
  header: EditingHeader | null
  lead: ReactNode
  body: ReactNode
  dialogs: ReactNode
  restart: (start: EditorStart) => void
  onDesignerMessage: DesignerBridge['onMessage']
  dock: DesignerDock | null
  focusStep: DesignerAbout | null
  selectStep: (name: string) => void
  actions: ReadonlyMap<string, ActionInfo>
  stepEdit: StepEdit
}

export interface StepEdit {
  ready: boolean
  newest: number
  has: (name: string) => boolean
  fields: (name: string) => ReactNode
  watch: (name: string | null) => void
  dirty: boolean
  blocked: string | null
  saving: boolean
  savedVersion: number | null
  savedStep: string | null
  activator: string
  save: () => void
  cancel: (name: string) => void
  discardNow: () => void
}

function alignInScroller(element: Element) {
  let parent = element.parentElement
  while (parent) {
    const { overflowY } = getComputedStyle(parent)
    if (
      (overflowY === 'auto' || overflowY === 'scroll') &&
      parent.scrollHeight > parent.clientHeight
    ) {
      parent.scrollTop += element.getBoundingClientRect().top - parent.getBoundingClientRect().top
      return
    }
    parent = parent.parentElement
  }
}

export function useDiagramEditor({
  api,
  show,
  head,
  shown,
  editing,
  cardEdit = false,
  mayEdit,
  isOwner,
  canActivate,
  onSaved,
  onActivate,
  onEditAsYaml,
  clearedStep = null,
  designing = false,
  onDesignerProposed,
  onDesignerSaved,
  backdrop,
}: {
  api: ApiClient
  show: WorkflowShow
  head: number | null
  shown: ShownVersion | null
  editing: boolean
  cardEdit?: boolean
  mayEdit: boolean
  isOwner: boolean
  canActivate: boolean
  onSaved: (version: number, activating?: boolean) => void
  onActivate?: (version: number) => void
  onEditAsYaml?: (start: Required<EditStart>) => void
  clearedStep?: string | null
  designing?: boolean
  onDesignerProposed?: () => void
  backdrop?: ReactNode
  onDesignerSaved?: (version: number | null) => void
}): DiagramEditorView {
  const beside = useDesignerBeside()
  const client = useMemo(() => workflowsApi(api), [api])
  const queryClient = useQueryClient()
  const forms = useFormSections()
  const { onDirtyChange } = forms
  const id = show.artifact_id
  const instance = show.instance === true
  const [target, setTarget] = useState<PanelTarget | null>(null)
  const [fieldStep, setFieldStep] = useState<string | null>(null)
  const [justSaved, setJustSaved] = useState<{ version: number; step: string | null } | null>(null)
  const router = useRouter()
  const wantsSettings = useRouterState({
    select: (state) => (state.location.search as Record<string, unknown>).panel === 'settings',
  })
  const viewport = useViewportHeight()
  const [frame, setFrame] = useState<HTMLDivElement | null>(null)
  const width = useElementWidth(frame)
  const fold = foldAt(width)
  const stacked = width > 0 && width < WIDE_MIN
  const panelBox = useRef<HTMLDivElement | null>(null)
  const [paneHost, setPaneHost] = useState<HTMLDivElement | null>(null)
  const host = useMemo(() => ({ element: paneHost }), [paneHost])
  useEffect(() => {
    if (!paneHost) return
    const place = () => {
      const canvas = paneHost.querySelector('.flow-diagram__canvas')
      const top = canvas
        ? Math.max(
            0,
            Math.round(canvas.getBoundingClientRect().top - paneHost.getBoundingClientRect().top),
          )
        : 0
      paneHost.style.setProperty('--pane-top', `${top}px`)
    }
    place()
    const watch = new ResizeObserver(place)
    watch.observe(paneHost)
    return () => watch.disconnect()
  }, [paneHost])
  const [dock, setDock] = useState<DesignerDock | null>(null)
  const [laneMode, pickLaneMode] = useLaneMode()
  const opened = target ? targetKey(target) : null
  const inCard = !stacked && target !== null && target.kind !== 'settings'
  const overlaid = !stacked && opened !== null && !inCard
  useDesignerCover(overlaid ? PANEL_COVER : 0)
  useEffect(() => {
    if (!frame) {
      setDock(null)
      return
    }
    const measure = () => {
      const box = frame.getBoundingClientRect()
      const next = { left: Math.round(box.left), right: Math.round(window.innerWidth - box.right) }
      setDock((prev) =>
        prev && prev.left === next.left && prev.right === next.right ? prev : next,
      )
    }
    measure()
    window.addEventListener('resize', measure)
    return () => window.removeEventListener('resize', measure)
  }, [frame, width])
  useEffect(() => {
    if (!stacked || opened === null) return
    const calm = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches === true
    panelBox.current?.scrollIntoView?.({ block: 'nearest', behavior: calm ? 'auto' : 'smooth' })
  }, [stacked, opened])
  const [start] = useState<EditorStart>(() => ({ head: head ?? 0, from: head ?? 0 }))
  const editor = useWorkflowEditor({
    client,
    id,
    start,
    scopeFor: [
      ...new Set(
        [target?.kind === 'step' ? target.name : null, fieldStep].filter(
          (name): name is string => name !== null,
        ),
      ),
    ],
    enabled: editing || designing || cardEdit,
    persist: id,
  })
  const restoredCopy = editor.restored && !editor.handedOver
  useEffect(() => {
    if (editor.dirty) EDITED_THIS_VISIT.add(id)
  }, [editor.dirty, id])
  useEffect(() => {
    if (restoredCopy && !EDITED_THIS_VISIT.has(id))
      toast.info('Your unsaved changes are back from before the page reloaded.')
  }, [restoredCopy, id])
  const live = editing || editor.dirty
  const working = live || cardEdit
  useReportWorkingCopy(id, editor.dirty)
  const { rebase, flush, restart } = editor
  const handOver = useCallback(
    (next: Required<EditStart>) => {
      restart({ head: next.head, from: next.head })
      onEditAsYaml?.(next)
    },
    [restart, onEditAsYaml],
  )
  const yaml = useYamlHandover({
    api,
    show,
    editor,
    onEditAsYaml: onEditAsYaml ? handOver : undefined,
  })
  const focusName = editing && target?.kind === 'step' ? target.name : null
  const focusStep = useMemo<DesignerAbout | null>(
    () =>
      focusName === null ? null : { name: focusName, title: titleOf(editor.titles, focusName) },
    [focusName, editor.titles],
  )
  const headYaml = show.version?.version_number === editor.base ? (show.version.yaml ?? null) : null
  const bridge = useDesignerBridge({
    artifactId: id,
    editor,
    headYaml,
    selectedStep: focusName !== null && focusName !== clearedStep ? focusName : null,
    onProposed: onDesignerProposed,
    onSaved: onDesignerSaved,
  })
  useEffect(() => {
    if (head !== null && head > editor.base) rebase(head)
  }, [head, editor.base, rebase])
  useEffect(() => {
    onDirtyChange(DIRTY_ID, editor.dirty)
  }, [onDirtyChange, editor.dirty])

  const agentAnswers = useQuery({
    queryKey: AGENT_ANSWERS_KEY,
    queryFn: () => agentAnswerCosts(api),
    enabled: !instance,
    staleTime: 60_000,
    retry: false,
  })
  const dsl = useQuery({
    queryKey: DSL_KEY(instance && mayEdit),
    queryFn: () => client.dsl(instance && mayEdit),
    staleTime: 5 * 60_000,
    retry: false,
  })
  const catalogue = dsl.data?.editor ?? undefined
  const contracts = useMemo(() => contractMap(dsl.data?.contracts), [dsl.data])
  const preview = editor.preview
  const fresh = preview !== null && preview.base_version === editor.base
  const savedHere = shown !== null && !editor.dirty && shown.version === editor.base
  const definition: Definition | undefined = !working
    ? shown?.definition
    : fresh && (!editor.checking || editor.dirty)
      ? (preview.definition as Definition)
      : savedHere
        ? shown.definition
        : (preview?.definition as Definition | undefined)
  const fromPreview = working && preview !== null && definition === preview.definition
  const scope = fresh ? preview.scope : undefined
  const nextRuns = fresh ? preview.next_runs : undefined
  const panelPreview = useMemo(
    () => (definition ? { definition, scope, nextRuns } : null),
    [definition, scope, nextRuns],
  )
  const bindingEditor = useBindingEditor({
    api,
    definition,
    editor,
    isOwner,
    schema: dsl.data?.json_schema ?? undefined,
  })
  const appNames = useServiceAppNames(client, instance)
  const boundNames = useBoundNames(api, target?.kind === 'settings' ? definition : null)
  const actions = useMemo(
    () =>
      new Map(
        [...contracts.values()].map((contract) => [
          contract.name,
          { title: contract.title, icon: contract.service_icon, service: contract.service },
        ]),
      ),
    [contracts],
  )
  const model = useMemo(
    () =>
      definition
        ? diagramModel(definition, {
            ...(live ? { edit: true } : { selectable: true }),
            appNames,
            actions,
          })
        : null,
    [definition, live, appNames, actions],
  )
  const steps = useMemo(() => stepsOf(definition), [definition])
  const activeName = fieldStep ?? (target?.kind === 'step' ? target.name : null)
  const openBody = activeName !== null ? steps.get(activeName) : undefined
  const jobApp =
    working && openBody?.call === APP_JOB
      ? isObj(openBody.input) && typeof openBody.input.app === 'string'
        ? openBody.input.app
        : ''
      : null
  const appJobs = useAppJobChoices(client, show, jobApp)
  const connectionTools = useConnectionTools(client, definition, working && !instance)
  const openCall =
    openBody !== undefined ? contracts.get(str(openBody.call) || str(openBody.action)) : undefined
  const readsData =
    !instance &&
    openBody !== undefined &&
    (('agent' in openBody &&
      (catalogue?.kinds.agent?.fields ?? []).some(
        (field: EditorField) => field.control === 'data_sources',
      )) ||
      (openCall?.inputs ?? []).some((input) => input.control === 'code'))
  const dataSources = useAgentDataChoices(api, readsData)
  const checksTools = working && !instance && isOwner
  const toolProviders = useMemo(
    () => agentToolProviders(catalogue, contracts),
    [catalogue, contracts],
  )
  const probed = useProviderConnections(
    client,
    checksTools && fromPreview && definition ? unboundProviders(toolProviders, definition) : [],
  )
  const toolGapsNow = useMemo(
    () =>
      checksTools && fromPreview
        ? toolGaps(toolProviders, contracts, definition, connectionTools, probed)
        : undefined,
    [checksTools, fromPreview, toolProviders, contracts, definition, connectionTools, probed],
  )
  const found = useMemo(
    () =>
      model && preview && fromPreview
        ? placeIssues(
            model,
            [
              ...preview.errors,
              ...(toolGapsNow ? toolIssues(model, steps, contracts, toolGapsNow) : []),
            ],
            steps,
            catalogue,
          )
        : [],
    [model, preview, fromPreview, steps, catalogue, toolGapsNow, contracts],
  )
  const [saveTried, setSaveTried] = useState(false)
  const unsaved = editor.dirty
  useEffect(() => {
    if (!unsaved) setSaveTried(false)
    else setJustSaved(null)
  }, [unsaved])
  const held = useMemo(
    () => notYetTouched(found, saveTried ? new Set<string>() : editor.ownInserts, editor.laterOps),
    [found, saveTried, editor.ownInserts, editor.laterOps],
  )
  const placed = useMemo(
    () => (held.size === 0 ? found : found.filter((entry) => !held.has(entry.id))),
    [found, held],
  )
  const readinessVersion = working ? editor.base : (shown?.version ?? null)
  const readiness = useQuery({
    queryKey: READINESS_KEY(id, false, readinessVersion),
    queryFn: () => client.readiness(id, false, readinessVersion),
    enabled: mayEdit && id !== '' && readinessVersion !== null,
    retry: false,
  })
  const readinessSteps = useMemo(() => readinessByStep(readiness.data?.checks), [readiness.data])
  const marks = useMemo(
    () => (model ? withReadinessMarks(model, problemMarks(model, placed), readinessSteps) : {}),
    [model, placed, readinessSteps],
  )
  const changed = bridge.highlighted
  const highlighted = useMemo(() => {
    if (!model || changed.size === 0) return undefined
    const nodes = new Set<string>()
    for (const [node, meta] of model.info)
      if (meta.stepKey !== undefined && changed.has(meta.stepKey)) nodes.add(node)
    return nodes
  }, [model, changed])

  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState<string | undefined>(undefined)
  const [discarding, setDiscarding] = useState(false)

  const select = useCallback(
    (next: PanelTarget | null) => {
      flush()
      setTarget(next)
    },
    [flush],
  )
  useEffect(() => {
    if (target?.kind === 'step' && definition && !steps.has(target.name)) setTarget(null)
  }, [target, definition, steps])
  const settled = model !== null
  const backToSettings = useRef(false)
  const openKind = useRef(target?.kind)
  useEffect(() => {
    if (openKind.current === 'settings' && target === null && backToSettings.current) {
      backToSettings.current = false
      const { pathname, searchStr } = router.state.location
      const params = new URLSearchParams(searchStr)
      params.set('tab', 'settings')
      params.delete('from')
      void router.navigate({ href: `${pathname}?${params.toString()}`, replace: true })
    }
    openKind.current = target?.kind
  }, [target, router])
  useEffect(() => {
    if (!wantsSettings || !settled) return
    setTarget({ kind: 'settings' })
    const { pathname, searchStr } = router.state.location
    const params = new URLSearchParams(searchStr)
    if (params.get('from') === 'settings') backToSettings.current = true
    const section = params.get('section')
    if (section) {
      const reach = (left: number) => {
        const group = document.querySelector(`[data-settings-group="${CSS.escape(section)}"]`)
        if (group) alignInScroller(group)
        else if (left > 0) window.setTimeout(() => reach(left - 1), 120)
      }
      window.setTimeout(() => reach(8), 60)
    }
    params.delete('panel')
    params.delete('section')
    const rest = params.toString()
    void router.navigate({ href: rest ? `${pathname}?${rest}` : pathname, replace: true })
  }, [wantsSettings, settled, router])

  const selectedNode = useMemo(() => {
    if (!model || !target) return null
    if (target.kind === 'start') return model.nodes[0]?.id ?? null
    if (target.kind === 'settings') return null
    const drawn = new Set(model.nodes.map((node) => node.id))
    for (const [node, meta] of model.info)
      if (meta.stepKey === target.name && !meta.gate && drawn.has(node)) return node
    return null
  }, [model, target])

  const open = useCallback(
    (node: string) => {
      if (!model) return
      if (node === model.nodes[0]?.id) {
        select({ kind: 'start' })
        return
      }
      const meta = model.info.get(node)
      if (!meta?.stepKey) return
      select({ kind: 'step', name: meta.stepKey, focus: meta.gate ? 'approval' : undefined })
    },
    [model, select],
  )
  const structure = useStructure({
    editor,
    model,
    definition,
    catalogue,
    loading: dsl.isPending,
    contracts,
    instance,
    forms,
    select,
    connectionTools,
  })

  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: SHOW_KEY(id) })
    void queryClient.invalidateQueries({ queryKey: [...ALL_OF(id), 'version'] })
    void queryClient.invalidateQueries({ queryKey: READINESS_ALL(id) })
    void queryClient.invalidateQueries({ queryKey: LIST_KEY })
  }
  const save = useMutation({
    mutationFn: ({
      yaml,
      base,
      note,
    }: {
      yaml: string
      base: number
      note: string
      activate: boolean
    }) => client.saveVersion(id, yaml, base, note || null),
    meta: { errorShownInline: true },
    onSuccess: (saved, { activate }) => {
      toast.success(savedText(saved.version_number, show.active_version, canActivate))
      refresh()
      setSaving(false)
      setJustSaved({ version: saved.version_number, step: fieldStep })
      restart({ head: saved.version_number, from: saved.version_number })
      onSaved(saved.version_number, activate && onActivate !== undefined)
      if (activate) onActivate?.(saved.version_number)
    },
    onError: async (error, { yaml }) => {
      if (definitionProblems(error, yaml)) {
        editor.retry()
        setSaveError(
          'Nothing was saved: your changes no longer pass the check. Keep editing to see the problems.',
        )
        return
      }
      if (staleBaseHead(error) === null) {
        setSaveError(refusalOf(error))
        return
      }
      refresh()
      const newest = await client.show(id).then(headOf, () => null)
      if (newest === null || newest <= editor.base) {
        setSaveError(
          'Someone saved a newer version while you were editing, so nothing was saved. Reload the page to see their version.',
        )
        return
      }
      setSaving(false)
      rebase(newest)
    },
  })

  const errors = fromPreview ? placed.length : 0
  const unchanged =
    preview !== null && preview.changes.steps.length === 0 && preview.changes.other.length === 0
  const saveBlocked = save.isPending
    ? 'Saving the new version…'
    : editor.failure
      ? 'Your changes could not be checked. Try again first.'
      : !preview || editor.checking
        ? 'Checking your changes…'
        : errors > 0 && held.size === 0
          ? `Fix the ${pluralize(errors, 'problem')} first.`
          : unchanged
            ? `Change something first: this is the same as version ${editor.base}.`
            : null

  const titles = editor.titles
  const namedAgents = useQuery({
    queryKey: AGENT_NAMES_KEY,
    queryFn: () => agentNames(api),
    enabled: !instance,
    staleTime: 60_000,
    retry: false,
  }).data
  const laned = useMemo(
    () =>
      model && definition && !instance
        ? runLanes({
            mode: beside ? 'none' : laneMode,
            model,
            definition,
            viewer: viewerOf(),
            design: true,
            loops: 'back',
            agentNames: namedAgents,
          })
        : null,
    [model, definition, instance, laneMode, beside, namedAgents],
  )
  const whoLanes = useMemo(() => {
    if (!model || !definition || instance) return null
    const who =
      laneMode === 'who' && laned?.rows
        ? laned
        : runLanes({
            mode: 'who',
            model,
            definition,
            viewer: viewerOf(),
            design: true,
            agentNames: namedAgents,
          })
    const byId = new Map(who.lanes.map((lane) => [lane.id, lane]))
    return new Map(who.nodes.map((node) => [node.id, node.lane ? byId.get(node.lane) : undefined]))
  }, [model, definition, instance, laneMode, laned, namedAgents])
  const panelMin = useRef(0)
  if (overlaid) panelMin.current = Math.max(PANEL_CANVAS_MIN, viewport - PANEL_CANVAS_CHROME)
  const canvasMin = panelMin.current > 0 ? Math.max(CANVAS_MIN, panelMin.current) : 0
  const items: NoteItem[] = []
  if (editor.replayed) {
    const count = editor.conflicts.length
    items.push({
      id: 'replayed',
      tone: count > 0 ? 'warn' : 'neutral',
      title: `Version ${editor.replayed.to} was saved while you edited`,
      detail:
        editor.from < editor.base
          ? `Your copy still starts from version ${editor.from}; saving now adds a version after version ${editor.base}.`
          : count > 0
            ? `Your changes are applied to it; ${pluralize(count, 'change')} no longer ${pluralWord(count, 'applies', 'apply')}. Nothing is saved until you save again.`
            : 'Your changes are applied to it. Nothing is saved until you save again.',
      onDismiss: editor.dismissReplay,
    })
  }
  for (const conflict of editor.conflicts) {
    items.push({
      id: `conflict:${conflict.index}`,
      tone: 'warn',
      title: conflict.title,
      detail: conflict.detail,
      action: { label: 'Drop it', onClick: () => editor.drop(conflict) },
    })
  }
  if (editor.failure) {
    items.push({
      id: 'preview-failed',
      tone: 'danger',
      title: 'Your changes could not be checked',
      detail: workflowError(editor.failure),
      action: { label: 'Try again', onClick: editor.retry },
    })
  }
  for (const entry of placed) {
    const inSettings = entry.step === null && settingsIssue(entry.key)
    if (entry.atField && !inSettings) continue
    const step = entry.step
    items.push({
      id: `problem:${entry.id}`,
      tone: 'danger',
      title: entry.text,
      detail: step
        ? `In the step “${titleOf(titles, step)}”.`
        : inSettings
          ? entry.key.startsWith('bindings.')
            ? 'In the workflow settings, under Used values.'
            : 'In the workflow settings.'
          : undefined,
      action: step
        ? { label: 'Show the step', onClick: () => select({ kind: 'step', name: step }) }
        : inSettings
          ? { label: 'Open settings', onClick: () => select({ kind: 'settings' }) }
          : undefined,
    })
  }
  for (const [index, warning] of (fromPreview ? (preview?.warnings ?? []) : []).entries()) {
    items.push({
      id: `warning:${index}`,
      tone: 'warn',
      title: sentence(warning.message),
      detail: 'A warning; you can still save.',
    })
  }

  const discard = () => {
    restart({ head: editor.base, from: editor.base })
    if (target?.kind === 'settings') setTarget(null)
  }
  const cancel = () => {
    if (cancelNeedsAsk(editor.dirty, unchanged)) setDiscarding(true)
    else discard()
  }
  const discardNow = () => {
    setDiscarding(false)
    onDirtyChange(DIRTY_ID, false)
    discard()
  }
  const startsOlder = editor.from < editor.base
  const requestSave = () => {
    if (held.size > 0) {
      setSaveTried(true)
      toast.warning(
        `Nothing was saved: the steps you added still have ${pluralize(held.size, 'problem')}. ${pluralWord(held.size, 'It is', 'They are')} marked now.`,
      )
      return
    }
    setSaveError(undefined)
    setSaving(true)
  }
  const changing = live && !cardEdit && (editor.dirty || editor.canRedo)
  let body: ReactNode
  if (!model) {
    body = editor.failure ? (
      <StateView
        state="failed"
        message={workflowError(editor.failure)}
        action={
          <Button type="button" variant="secondary" size="small" onClick={editor.retry}>
            Try again
          </Button>
        }
      />
    ) : (
      <StateView state="loading" message="Preparing the workflow for editing…" />
    )
  } else {
    const fieldsOf = (shownTarget: PanelTarget) => ({
      target: shownTarget,
      editor: {
        preview: panelPreview,
        revision: editor.revision,
        apply: editor.apply,
        applyGroup: editor.applyGroup,
        applyTogether: editor.applyTogether,
      },
      catalogue,
      contracts,
      placed,
      forms,
      structure: live ? structure.panel(shownTarget) : undefined,
      catalogueState: (dsl.isPending ? 'pending' : dsl.isError ? 'failed' : 'ready') as
        | 'pending'
        | 'failed'
        | 'ready',
      onRetryCatalogue: () => void dsl.refetch(),
      onEditAsYaml: live ? yaml.editAsYaml : undefined,
      bindings: live ? bindingEditor.tools : undefined,
      readOnly: !live,
      instance,
      appJobs,
      problemChecks: shownTarget.kind === 'step' ? readinessSteps.get(shownTarget.name) : undefined,
      onOpenSettings: () => select({ kind: 'settings' }),
      connectionTools,
      toolGaps: toolGapsNow,
      agentAnswers: agentAnswers.data,
      dataSources: readsData ? dataSources : undefined,
      boundNames,
    })
    const cardBody =
      inCard && target && selectedNode
        ? target.kind === 'step'
          ? steps.get(target.name)
          : (definition as Record<string, unknown> | undefined)
        : undefined
    const card =
      inCard && target && selectedNode && cardBody
        ? {
            label: headingOf(target, cardBody),
            onClose: () => select(null),
            render: () => (
              <DesignStepCard
                kindLabel={stepKindWords(target, cardBody, catalogue, contracts)}
                title={headingOf(target, cardBody)}
                lane={whoLanes?.get(selectedNode)}
                menu={
                  live && target.kind === 'step' ? structure.stepActions(target.name) : undefined
                }
                onClose={() => select(null)}
                footer={
                  live ? (
                    <CardSave
                      dirty={editor.dirty}
                      saving={save.isPending}
                      blocked={saveBlocked}
                      activator={canActivate ? 'you' : 'the owner'}
                      runVersion={null}
                      onSave={requestSave}
                      onCancel={cancel}
                    />
                  ) : undefined
                }
              >
                <StepFields {...fieldsOf(target)} />
              </DesignStepCard>
            ),
          }
        : undefined
    const diagram = (
      <Suspense fallback={<StateView state="loading" message="Drawing the workflow…" />}>
        <FlowDiagram
          label="Workflow diagram"
          nodes={laned?.nodes ?? model.nodes}
          edges={laned ? laned.edges : model.edges}
          lanes={instance ? undefined : laned?.rows ? laned.lanes : WORKFLOW_LANES}
          laneRows={laned?.rows === true}
          compact
          legendSlot={
            instance || beside ? undefined : <LaneSwitch mode={laneMode} onPick={pickLaneMode} />
          }
          wrap
          stack={beside}
          selectedId={selectedNode}
          selectedCard={card}
          onOpen={open}
          insertMenu={live ? structure.insertMenu : undefined}
          cardMenu={live ? structure.cardMenu : undefined}
          moveTargets={live ? structure.moveTargets : undefined}
          onMove={live ? structure.onMove : undefined}
          problems={live || readinessSteps.size > 0 ? marks : undefined}
          highlighted={live ? highlighted : undefined}
          coveredRight={overlaid ? PANEL_COVER : 0}
          onBackgroundClick={overlaid || inCard ? () => select(null) : undefined}
          minHeight={stacked ? 0 : canvasMin}
        />
      </Suspense>
    )
    const panel =
      target && !inCard ? (
        <StepPanel
          key={targetKey(target)}
          overlay={!stacked}
          {...fieldsOf(target)}
          menu={live && target.kind === 'step' ? structure.stepActions(target.name) : undefined}
          footer={
            live && editor.dirty && target.kind === 'settings' ? (
              <CardSave
                dirty
                saving={save.isPending}
                blocked={saveBlocked}
                activator={canActivate ? 'you' : 'the owner'}
                runVersion={null}
                onSave={requestSave}
                onCancel={cancel}
              />
            ) : undefined
          }
          onClose={() => setTarget(null)}
        />
      ) : null
    body = (
      <PaneHostContext.Provider value={stacked ? null : host}>
        <div
          ref={stacked ? undefined : setPaneHost}
          className={
            stacked
              ? 'tw:flex tw:flex-col tw:gap-4'
              : overlaid
                ? 'tw:relative tw:min-w-0 tw:overflow-clip'
                : 'tw:relative tw:min-w-0'
          }
        >
          <div className="tw:min-w-0">{backdrop ?? diagram}</div>
          {stacked ? (
            panel ? (
              <div ref={panelBox} className="tw:min-w-0">
                {panel}
              </div>
            ) : null
          ) : paneHost ? (
            panel
          ) : null}
        </div>
      </PaneHostContext.Provider>
    )
  }

  const bar = (
    <EditBar
      canUndo={editor.canUndo}
      canRedo={editor.canRedo}
      saving={save.isPending}
      saveBlocked={saveBlocked}
      yaml={yaml}
      fold={fold}
      onUndo={editor.undo}
      onRedo={editor.redo}
      onCancel={cancel}
      onSettings={() => select({ kind: 'settings' })}
      onSave={requestSave}
      commit={!inCard && !(live && editor.dirty && target?.kind === 'settings')}
    />
  )

  const header: EditingHeader | null = changing
    ? {
        title: startsOlder
          ? `Starting from version ${editor.from}`
          : `Changes to version ${editor.base}`,
        badges: (
          <span className="tw:inline-flex tw:min-h-6 tw:items-center tw:gap-2">
            {errors > 0 ? <StatusMark tone="failed" label={pluralize(errors, 'problem')} /> : null}
            {editor.checking && preview ? (
              <StatusMark tone="running" label="Checking your changes…" />
            ) : null}
          </span>
        ),
        description: startsOlder
          ? `Saving adds a version after version ${editor.base}. ${target?.kind === 'settings' ? 'Change the settings.' : 'Select a step to change it.'}`
          : `${target?.kind === 'settings' ? 'Change the settings.' : 'Select a step or the start to change it.'} Saving adds a new version; nothing runs until ${canActivate ? 'you activate' : 'the owner activates'} it.`,
        actions: stacked ? undefined : bar,
      }
    : null

  const lead =
    changing && (stacked || items.length > 0) ? (
      <>
        {stacked ? bar : null}
        {items.length > 0 ? (
          <Note
            heading={errors > 0 ? 'Fix these before saving' : undefined}
            items={byUrgency(items)}
          />
        ) : null}
      </>
    ) : null

  const saveWith = (activate: boolean) => (note: string) => {
    if (!preview) return
    setSaveError(undefined)
    save.mutate({ yaml: preview.yaml, base: editor.previewBase ?? editor.base, note, activate })
  }
  const dialogs = (
    <>
      {saving && preview ? (
        <SaveVersionDialog
          base={editor.base}
          changes={preview.changes}
          titles={titles}
          canActivate={canActivate}
          destinationChanged={destinationChanged(editor.ops, definition, contracts)}
          saving={save.isPending}
          error={saveError}
          onCancel={() => {
            setSaving(false)
            setSaveError(undefined)
          }}
          onSave={saveWith(false)}
          onSaveAndActivate={onActivate ? saveWith(true) : undefined}
        />
      ) : null}
      {live ? structure.dialog : null}
      <ConfirmAction
        open={discarding}
        title="Discard your unsaved changes?"
        body={`Your changes to version ${editor.base} are not saved and will be lost.`}
        confirmLabel="Discard changes"
        cancelLabel="Keep editing"
        busy={false}
        tone="danger"
        onCancel={() => setDiscarding(false)}
        onConfirm={discardNow}
      />
      {bindingEditor.dialog}
      <LeaveGuard dirty={forms.dirty} allows={sameWorkflowEditor} />
    </>
  )

  const cancelStep = (name: string) => {
    const changes = preview?.changes
    const outside =
      !changes || changes.other.length > 0 || changes.steps.some((change) => change.name !== name)
    if (editor.dirty && outside) setDiscarding(true)
    else discardNow()
  }
  const fieldsFor = (name: string): ReactNode => {
    const at: PanelTarget = { kind: 'step', name }
    return (
      <StepFields
        key={targetKey(at)}
        target={at}
        editor={{
          preview: panelPreview,
          revision: editor.revision,
          apply: editor.apply,
          applyGroup: editor.applyGroup,
          applyTogether: editor.applyTogether,
        }}
        catalogue={catalogue}
        contracts={contracts}
        placed={placed}
        forms={forms}
        structure={structure.panel(at)}
        catalogueState={dsl.isPending ? 'pending' : dsl.isError ? 'failed' : 'ready'}
        onRetryCatalogue={() => void dsl.refetch()}
        onEditAsYaml={yaml.editAsYaml}
        bindings={bindingEditor.tools}
        instance={instance}
        appJobs={appJobs}
        problemChecks={readinessSteps.get(name)}
        connectionTools={connectionTools}
        toolGaps={toolGapsNow}
        agentAnswers={agentAnswers.data}
        dataSources={readsData ? dataSources : undefined}
      />
    )
  }
  const watch = useCallback((name: string | null) => {
    setFieldStep(name)
  }, [])
  const stepEdit: StepEdit = {
    ready: cardEdit && definition !== undefined,
    newest: editor.base,
    has: (name) => steps.has(name),
    fields: fieldsFor,
    watch,
    dirty: editor.dirty,
    blocked: saveBlocked,
    saving: save.isPending,
    savedVersion: justSaved?.version ?? null,
    savedStep: justSaved?.step ?? null,
    activator: canActivate ? 'you' : 'the owner',
    save: requestSave,
    cancel: cancelStep,
    discardNow,
  }

  return {
    frame: setFrame,
    live,
    dirty: editor.dirty,
    definition,
    header,
    lead,
    body,
    dialogs,
    restart,
    onDesignerMessage: bridge.onMessage,
    dock,
    focusStep,
    selectStep: (name) => select({ kind: 'step', name }),
    actions,
    stepEdit,
  }
}
