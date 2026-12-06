import { Button } from '@keboola/design'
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
import { StepPanel, targetKey, type PanelTarget } from './StepPanel'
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
  actions: ReadonlyMap<string, ActionInfo>
}

export function useDiagramEditor({
  api,
  show,
  head,
  shown,
  editing,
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
}: {
  api: ApiClient
  show: WorkflowShow
  head: number | null
  shown: ShownVersion | null
  editing: boolean
  mayEdit: boolean
  isOwner: boolean
  canActivate: boolean
  onSaved: (version: number, activating?: boolean) => void
  onActivate?: (version: number) => void
  onEditAsYaml?: (start: Required<EditStart>) => void
  clearedStep?: string | null
  designing?: boolean
  onDesignerProposed?: () => void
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
  const router = useRouter()
  const wantsSettings = useRouterState({
    select: (state) => (state.location.search as Record<string, unknown>).panel === 'settings',
  })
  const wantsStep = useRouterState({
    select: (state) => {
      const step = (state.location.search as Record<string, unknown>).step
      return typeof step === 'string' && step !== '' ? step : null
    },
  })
  const wantsVersion = useRouterState({
    select: (state) => {
      const version = (state.location.search as Record<string, unknown>).diagramVersion
      return typeof version === 'string' && /^\d+$/.test(version) ? Number(version) : null
    },
  })
  const viewport = useViewportHeight()
  const [frame, setFrame] = useState<HTMLDivElement | null>(null)
  const width = useElementWidth(frame)
  const fold = foldAt(width)
  const stacked = width > 0 && width < WIDE_MIN
  useDesignerCover(!stacked && target !== null ? PANEL_COVER : 0)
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
  const opened = target ? targetKey(target) : null
  const overlaid = !stacked && opened !== null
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
    scopeFor: target?.kind === 'step' ? [target.name] : [],
    enabled: editing || designing,
    persist: id,
  })
  const restoredCopy = editor.restored
  useEffect(() => {
    if (restoredCopy) toast.info('Your unsaved changes are back from before the page reloaded.')
  }, [restoredCopy])
  const live = editing || editor.dirty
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
  const definition: Definition | undefined = !live
    ? shown?.definition
    : fresh && (!editor.checking || editor.dirty)
      ? (preview.definition as Definition)
      : savedHere
        ? shown.definition
        : (preview?.definition as Definition | undefined)
  const fromPreview = live && preview !== null && definition === preview.definition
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
  const openBody = target?.kind === 'step' ? steps.get(target.name) : undefined
  const jobApp =
    live && openBody?.call === APP_JOB
      ? isObj(openBody.input) && typeof openBody.input.app === 'string'
        ? openBody.input.app
        : ''
      : null
  const appJobs = useAppJobChoices(client, show, jobApp)
  const connectionTools = useConnectionTools(client, definition, live && !instance)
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
  const checksTools = live && !instance && isOwner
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
  }, [unsaved])
  const held = useMemo(
    () => notYetTouched(found, saveTried ? new Set<string>() : editor.ownInserts, editor.laterOps),
    [found, saveTried, editor.ownInserts, editor.laterOps],
  )
  const placed = useMemo(
    () => (held.size === 0 ? found : found.filter((entry) => !held.has(entry.id))),
    [found, held],
  )
  const readinessVersion = live ? editor.base : (shown?.version ?? null)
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
  const shownVersion = shown?.version ?? null
  const editorDirty = editor.dirty
  useEffect(() => {
    if (!wantsStep || !settled) return
    if (wantsVersion !== null && shownVersion !== wantsVersion && !editorDirty) return
    if (steps.has(wantsStep)) setTarget({ kind: 'step', name: wantsStep })
    const { pathname, searchStr } = router.state.location
    const params = new URLSearchParams(searchStr)
    params.delete('step')
    params.delete('diagramVersion')
    const rest = params.toString()
    void router.navigate({ href: rest ? `${pathname}?${rest}` : pathname, replace: true })
  }, [wantsStep, wantsVersion, shownVersion, editorDirty, settled, steps, router])
  useEffect(() => {
    if (!wantsSettings || !settled) return
    setTarget({ kind: 'settings' })
    const { pathname, searchStr } = router.state.location
    const params = new URLSearchParams(searchStr)
    params.delete('panel')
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
  const panelMin = useRef(0)
  if (opened !== null) panelMin.current = Math.max(PANEL_CANVAS_MIN, viewport - PANEL_CANVAS_CHROME)
  const canvasMin = Math.max(CANVAS_MIN, panelMin.current)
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

  const discard = () => restart({ head: editor.base, from: editor.base })
  const cancel = () => {
    if (editor.dirty) setDiscarding(true)
    else discard()
  }
  const startsOlder = editor.from < editor.base
  const changing = live && (editor.dirty || editor.canRedo)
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
    const diagram = (
      <Suspense fallback={<StateView state="loading" message="Drawing the workflow…" />}>
        <FlowDiagram
          label="Workflow diagram"
          nodes={model.nodes}
          edges={model.edges}
          lanes={instance ? undefined : WORKFLOW_LANES}
          wrap
          stack={beside}
          selectedId={selectedNode}
          onOpen={open}
          insertMenu={live ? structure.insertMenu : undefined}
          cardMenu={live ? structure.cardMenu : undefined}
          moveTargets={live ? structure.moveTargets : undefined}
          onMove={live ? structure.onMove : undefined}
          problems={live || readinessSteps.size > 0 ? marks : undefined}
          highlighted={live ? highlighted : undefined}
          coveredRight={overlaid ? PANEL_COVER : 0}
          onBackgroundClick={overlaid ? () => select(null) : undefined}
          minHeight={stacked ? 0 : canvasMin}
        />
      </Suspense>
    )
    const panel = target ? (
      <StepPanel
        key={targetKey(target)}
        overlay={!stacked}
        target={target}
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
        structure={live ? structure.panel(target) : undefined}
        menu={live && target.kind === 'step' ? structure.stepActions(target.name) : undefined}
        catalogueState={dsl.isPending ? 'pending' : dsl.isError ? 'failed' : 'ready'}
        onRetryCatalogue={() => void dsl.refetch()}
        onClose={() => setTarget(null)}
        onEditAsYaml={live ? yaml.editAsYaml : undefined}
        bindings={live ? bindingEditor.tools : undefined}
        readOnly={!live}
        instance={instance}
        appJobs={appJobs}
        problemChecks={target.kind === 'step' ? readinessSteps.get(target.name) : undefined}
        onOpenSettings={() => select({ kind: 'settings' })}
        connectionTools={connectionTools}
        toolGaps={toolGapsNow}
        agentAnswers={agentAnswers.data}
        dataSources={readsData ? dataSources : undefined}
        boundNames={boundNames}
      />
    ) : null
    body = (
      <PaneHostContext.Provider value={stacked ? null : host}>
        <div
          ref={stacked ? undefined : setPaneHost}
          className={
            stacked ? 'tw:flex tw:flex-col tw:gap-4' : 'tw:relative tw:min-w-0 tw:overflow-clip'
          }
        >
          <div className="tw:min-w-0">{diagram}</div>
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
      onSave={() => {
        if (held.size > 0) {
          setSaveTried(true)
          toast.warning(
            `Nothing was saved: the steps you added still have ${pluralize(held.size, 'problem')}. ${pluralWord(held.size, 'It is', 'They are')} marked now.`,
          )
          return
        }
        setSaveError(undefined)
        setSaving(true)
      }}
    />
  )

  const header: EditingHeader | null = changing
    ? {
        title: startsOlder
          ? `Starting from version ${editor.from}`
          : `Changes to version ${editor.base}`,
        badges:
          errors > 0 || (editor.checking && preview) ? (
            <>
              {errors > 0 ? (
                <StatusMark tone="failed" label={pluralize(errors, 'problem')} />
              ) : null}
              {editor.checking && preview ? (
                <StatusMark tone="running" label="Checking your changes…" />
              ) : null}
            </>
          ) : undefined,
        description: startsOlder
          ? `Saving adds a version after version ${editor.base}. Select a step to change it.`
          : `Select a step or the start to change it. Saving adds a new version; nothing runs until ${canActivate ? 'you activate' : 'the owner activates'} it.`,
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
        onConfirm={() => {
          setDiscarding(false)
          onDirtyChange(DIRTY_ID, false)
          discard()
        }}
      />
      {bindingEditor.dialog}
      {forms.guard}
    </>
  )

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
    actions,
  }
}
