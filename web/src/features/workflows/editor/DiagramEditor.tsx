import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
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
import { ALL_OF, DSL_KEY, LIST_KEY, READINESS_ALL, SHOW_KEY } from '../keys'
import { APP_JOB, isObj } from '../present'
import { useAppJobChoices, useServiceAppNames } from '../ServiceJobPicker'
import type { Definition, WorkflowShow } from '../types'
import { useBindingEditor } from './BindingsSection'
import { EditBar, type EditBarFold } from './EditBar'
import { contractMap, destinationChanged, stepsOf, titleOf } from './ops'
import { placeIssues, problemMarks, sentence } from './problems'
import { SaveVersionDialog } from './SaveVersionDialog'
import { StepPanel, targetKey, type PanelTarget } from './StepPanel'
import { useStructure } from './StructureSection'
import { useDesignerBridge, type DesignerBridge } from './useDesignerBridge'
import { useWorkflowEditor, type EditorStart } from './useWorkflowEditor'
import { useYamlHandover } from './YamlView'

const FlowDiagram = lazy(() =>
  import('../../../patterns/FlowDiagram').then((module) => ({ default: module.FlowDiagram })),
)

const DIRTY_ID = 'workflow-diagram-editor'
const WIDE_MIN = 900
const FULL_ROW_MIN = 560
const SHORT_ROW_MIN = 360
const PANEL_COVER = 416
const CANVAS_MIN = 520

function foldAt(width: number): EditBarFold {
  if (width === 0 || width >= FULL_ROW_MIN) return 'none'
  return width >= SHORT_ROW_MIN ? 'yaml' : 'all'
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
  meta?: ReactNode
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
  onSaved: (version: number) => void
  onEditAsYaml?: (start: Required<EditStart>) => void
  clearedStep?: string | null
  designing?: boolean
  onDesignerProposed?: () => void
  onDesignerSaved?: (version: number | null) => void
}): DiagramEditorView {
  const client = useMemo(() => workflowsApi(api), [api])
  const queryClient = useQueryClient()
  const forms = useFormSections()
  const { onDirtyChange } = forms
  const id = show.artifact_id
  const instance = show.instance === true
  const [target, setTarget] = useState<PanelTarget | null>(null)
  const [frame, setFrame] = useState<HTMLDivElement | null>(null)
  const width = useElementWidth(frame)
  const fold = foldAt(width)
  const stacked = width > 0 && width < WIDE_MIN
  const panelBox = useRef<HTMLDivElement | null>(null)
  const [paneHost, setPaneHost] = useState<HTMLDivElement | null>(null)
  const host = useMemo(() => ({ element: paneHost }), [paneHost])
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
  })
  const live = editing || editor.dirty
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

  const dsl = useQuery({
    queryKey: DSL_KEY(instance && mayEdit),
    queryFn: () => client.dsl(instance && mayEdit),
    staleTime: 5 * 60_000,
    retry: false,
    enabled: live || target !== null,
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
  const panelPreview = useMemo(
    () => (definition ? { definition, scope } : null),
    [definition, scope],
  )
  const bindingEditor = useBindingEditor({
    api,
    definition,
    editor,
    isOwner,
    schema: dsl.data?.json_schema ?? undefined,
  })
  const appNames = useServiceAppNames(client, instance)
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
  const placed = useMemo(
    () =>
      model && preview && fromPreview ? placeIssues(model, preview.errors, steps, catalogue) : [],
    [model, preview, fromPreview, steps, catalogue],
  )
  const marks = useMemo(() => (model ? problemMarks(model, placed) : {}), [model, placed])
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

  const selectedNode = useMemo(() => {
    if (!model || !target) return null
    if (target.kind === 'workflow') return model.nodes[0]?.id ?? null
    let fallback: string | null = null
    for (const [node, meta] of model.info) {
      if (meta.stepKey !== target.name) continue
      if ((meta.gate === true) === (target.focus === 'approval')) return node
      fallback ??= node
    }
    return fallback
  }, [model, target])

  const open = useCallback(
    (node: string) => {
      if (!model) return
      if (node === model.nodes[0]?.id) {
        select({ kind: 'workflow' })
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
  })

  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: SHOW_KEY(id) })
    void queryClient.invalidateQueries({ queryKey: [...ALL_OF(id), 'version'] })
    void queryClient.invalidateQueries({ queryKey: READINESS_ALL(id) })
    void queryClient.invalidateQueries({ queryKey: LIST_KEY })
  }
  const save = useMutation({
    mutationFn: ({ yaml, base, note }: { yaml: string; base: number; note: string }) =>
      client.saveVersion(id, yaml, base, note || null),
    meta: { errorShownInline: true },
    onSuccess: (saved) => {
      toast.success(savedText(saved.version_number, show.active_version, canActivate))
      refresh()
      setSaving(false)
      restart({ head: saved.version_number, from: saved.version_number })
      onSaved(saved.version_number)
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

  const errors = fromPreview ? (preview?.errors.length ?? 0) : 0
  const unchanged =
    preview !== null && preview.changes.steps.length === 0 && preview.changes.other.length === 0
  const saveBlocked = save.isPending
    ? 'Saving the new version…'
    : editor.failure
      ? 'Your changes could not be checked. Try again first.'
      : !preview || editor.checking
        ? 'Checking your changes…'
        : errors > 0
          ? `Fix the ${pluralize(errors, 'problem')} first.`
          : unchanged
            ? `Change something first: this is the same as version ${editor.base}.`
            : null

  const titles = editor.titles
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
    if (entry.atField) continue
    const step = entry.step
    items.push({
      id: `problem:${entry.id}`,
      tone: 'danger',
      title: entry.text,
      detail: step ? `In the step “${titleOf(titles, step)}”.` : undefined,
      action: step
        ? { label: 'Show the step', onClick: () => select({ kind: 'step', name: step }) }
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
          selectedId={selectedNode}
          onOpen={open}
          insertMenu={live ? structure.insertMenu : undefined}
          cardMenu={live ? structure.cardMenu : undefined}
          problems={live ? marks : undefined}
          highlighted={live ? highlighted : undefined}
          coveredRight={overlaid ? PANEL_COVER : 0}
          onBackgroundClick={overlaid ? () => select(null) : undefined}
          minHeight={stacked ? 0 : CANVAS_MIN}
        />
      </Suspense>
    )
    const panel = target ? (
      <StepPanel
        key={targetKey(target)}
        overlay={!stacked}
        target={target}
        editor={{ preview: panelPreview, revision: editor.revision, apply: editor.apply }}
        catalogue={catalogue}
        contracts={contracts}
        placed={placed}
        forms={forms}
        structure={live ? structure.panel(target) : undefined}
        catalogueState={dsl.isPending ? 'pending' : dsl.isError ? 'failed' : 'ready'}
        onRetryCatalogue={() => void dsl.refetch()}
        onClose={() => setTarget(null)}
        onEditAsYaml={live ? yaml.editAsYaml : undefined}
        bindings={live ? bindingEditor.tools : undefined}
        readOnly={!live}
        instance={instance}
        appJobs={appJobs}
      />
    ) : null
    body = stacked ? (
      <div className="tw:flex tw:flex-col tw:gap-4">
        <div className="tw:min-w-0">{diagram}</div>
        {panel ? (
          <div ref={panelBox} className="tw:min-w-0">
            {panel}
          </div>
        ) : null}
      </div>
    ) : (
      <PaneHostContext.Provider value={host}>
        <div ref={setPaneHost} className="tw:relative tw:min-w-0 tw:overflow-hidden">
          {diagram}
          {paneHost ? panel : null}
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
      onSave={() => {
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
          errors > 0 ? (
            <StatusMark tone="failed" label={pluralize(errors, 'problem')} />
          ) : undefined,
        meta: editor.checking && preview ? 'Checking your changes…' : undefined,
        description: startsOlder
          ? `Saving adds a version after version ${editor.base}. Select a step to change it.`
          : `Select a step or the start to change it. Saving adds a new version; nothing runs until ${canActivate ? 'you activate' : 'the owner activates'} it.`,
        actions: stacked ? undefined : bar,
      }
    : null

  const lead = changing ? (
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
          onSave={(note) => {
            setSaveError(undefined)
            save.mutate({ yaml: preview.yaml, base: editor.previewBase ?? editor.base, note })
          }}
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
