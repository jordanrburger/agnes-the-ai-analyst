import { useRouter, useRouterState } from '@tanstack/react-router'
import { Button, Label, Select } from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useId, useMemo, useState, type ReactNode } from 'react'
import { FactList, IconButton, LoadFailed, Note, StateView, useNarrow } from '../../patterns'
import { SectionCard } from '../../patterns/SectionCard'
import type { ApiClient } from '../../api/client'
import { workflowsApi } from './api'
import { diagramModel, stepAnchor, type DiagramModel } from './diagram'
import { DefinitionEditor, type EditStart } from './DefinitionEditor'
import { useDesignerSurface, useDesignerView } from './WorkflowDesigner'
import { ALL_OF, DEFINITION_KEY, LIST_KEY, READINESS_ALL, SHOW_KEY } from './keys'
import { versionChoices } from './runVersion'
import { RecipientsPreviewDialog } from './RecipientsPreview'
import { HeldHint } from './HeldHint'
import { useServiceAppNames } from './ServiceJobPicker'
import { NO_RUN, RunOverlayDiagram } from './RunOverlay'
import { RunDetail } from './RunDetail'
import type { RunPicker } from './RunStrip'
import { CollectionName } from './StepFacts'
import { workflowPage, workflowRunHref, workflowRunsHref } from './paths'
import { toast } from '../../patterns/toast'
import { summarizeSteps, workflowState, type StepSummary } from './present'
import type { Definition, WorkflowShow } from './types'
import { useDiagramEditor } from './editor/DiagramEditor'
import { useHoldBelow } from './editor/holdInPlace'
import { SavedVersionNote } from './SavedVersionNote'
import { UndoControl } from './UndoControl'
import { workflowError } from './errors'

const RECIPIENTS = 'agnes.recipients'
const NOTHING = (): void => {}
const NO_MODEL: DiagramModel = { nodes: [], edges: [], info: new Map(), slots: [] }
const NARROW_EDIT =
  'Editing in Design needs a wider screen. Use the designer chat or Version history instead.'

function collectionOf(step: StepSummary): string | undefined {
  return step.details.find((detail) => detail.collection)?.collection
}

function readerReason(show: WorkflowShow): string {
  if (show.can_manage === true && show.instance === true)
    return 'Only an admin changes a service workflow.'
  if (show.viewer_is_deputy === true)
    return 'A deputy changes a workflow only as one of its Editors; the owner can make you one.'
  return 'Only the owner and the workflow’s Editors change it.'
}

export function DiagramTab({
  show,
  api,
  viewerId,
  canEdit = false,
  designable = false,
  onActivate,
  blockedReason,
  canStartRuns = false,
  runId,
  runPicker,
  backdrop,
}: {
  show: WorkflowShow
  api: ApiClient
  viewerId?: string
  canEdit?: boolean
  designable?: boolean
  onActivate?: (version: number) => void
  blockedReason?: (version: number) => string | undefined
  canStartRuns?: boolean
  runId?: string | null
  runPicker?: RunPicker
  backdrop?: ReactNode
}) {
  const client = useMemo(() => workflowsApi(api), [api])
  const queryClient = useQueryClient()
  const [previewing, setPreviewing] = useState<string | null>(null)
  const isOwner = viewerId !== undefined && show.owner_user_id === viewerId
  const router = useRouter()
  const selectId = useId()
  const heldId = useId()
  const id = show.artifact_id
  const [saved, setSaved] = useState<number | null>(null)
  const [activating, setActivating] = useState<number | null>(null)
  const listed = show.versions[0]?.version_number ?? show.version?.version_number ?? null
  const head = saved !== null && (listed === null || saved > listed) ? saved : listed
  const active = show.active_version ?? null
  const basis = `${active}:${head}`
  const search = useRouterState({ select: (state) => state.location.search }) as Record<
    string,
    unknown
  >
  const versionParam = Number(search.version)
  const askedVersion = Number.isInteger(versionParam) && versionParam > 0 ? versionParam : null
  const [pick, setPick] = useState<{ version: number; basis: string } | null>(() =>
    askedVersion !== null
      ? { version: askedVersion, basis }
      : search.panel === 'settings' && head !== null
        ? { version: head, basis }
        : null,
  )
  const [versionSeen, setVersionSeen] = useState(askedVersion)
  if (versionSeen !== askedVersion) {
    setVersionSeen(askedVersion)
    if (askedVersion !== null) setPick({ version: askedVersion, basis })
  }
  const narrow = useNarrow()
  const [yamlStart, setYamlStart] = useState<EditStart | null>(null)
  const [above, setAbove] = useState<HTMLDivElement | null>(null)
  useHoldBelow(above)
  const [held, setHeld] = useState(false)
  const explicit = pick && pick.basis === basis ? pick.version : null
  const base = versionChoices(active, head)
  const extras = [pick?.version ?? null].filter(
    (version): version is number => version !== null && !base.some((c) => c.value === version),
  )
  const choices = [
    ...base,
    ...extras.map((version) => ({ value: version, label: `Version ${version}` })),
  ]
  const wanted = held ? head : (explicit ?? active ?? head)
  const loaded = wanted !== null && show.version?.version_number === wanted
  const fetched = useQuery({
    queryKey: DEFINITION_KEY(id, wanted),
    queryFn: async () => (await client.show(id, wanted)).version ?? null,
    enabled: wanted !== null && !loaded,
    retry: false,
  })
  const version = loaded ? show.version : fetched.data
  const definition = version?.definition as Definition | null | undefined
  const shown = useMemo(
    () => (version && definition ? { version: version.version_number, definition } : null),
    [version, definition],
  )
  const runParam = runId ?? null
  const stepParam = typeof search.step === 'string' && search.step !== '' ? search.step : null
  const fromUrl = runParam !== null
  const [chosenRun, setChosenRun] = useState<string | null>(null)
  const [runSeen, setRunSeen] = useState(runParam)
  if (runSeen !== runParam) {
    setRunSeen(runParam)
    setChosenRun(null)
  }
  const trashed = show.artifact_status === 'trashed'
  const mayEdit = canEdit && !trashed && head !== null
  const onHead = wanted !== null && wanted === head
  const inRuns = runId != null
  const editsHead = onHead || inRuns
  const editHere = mayEdit && editsHead
  const runPicked = chosenRun !== null ? chosenRun !== NO_RUN : fromUrl
  const editorFree = editHere && !narrow && yamlStart === null
  const editing = editorFree && !runPicked
  const cardEdit = editorFree && runPicked
  const finish = (next: number, activating = false) => {
    setYamlStart(null)
    setSaved(next)
    setActivating(activating ? next : null)
    setPick({ version: next, basis: `${active}:${next}` })
  }
  const designerView = useDesignerView()
  const [clearedStep, setClearedStep] = useState<string | null>(null)
  const toDesign = useCallback(
    (extra: Record<string, string> = {}) => {
      const query = new URLSearchParams({ tab: 'diagram', ...extra }).toString()
      void router.navigate({ href: `${workflowPage(id, show.instance)}?${query}` })
    },
    [router, id, show.instance],
  )
  const showDraft = useCallback(() => {
    setChosenRun(NO_RUN)
    if (inRuns) toDesign()
  }, [inRuns, toDesign])
  const [designerSave, setDesignerSave] = useState<number | null>(null)
  const refreshSaved = useCallback(
    (version: number | null) => {
      void queryClient.invalidateQueries({ queryKey: SHOW_KEY(id) })
      void queryClient.invalidateQueries({ queryKey: [...ALL_OF(id), 'version'] })
      void queryClient.invalidateQueries({ queryKey: READINESS_ALL(id) })
      void queryClient.invalidateQueries({ queryKey: LIST_KEY })
      if (version === null) return
      setSaved(version)
      setPick({ version, basis: `${active}:${version}` })
    },
    [queryClient, id, active],
  )
  const designerSaved = useCallback(
    (version: number | null) => {
      setDesignerSave(version)
      refreshSaved(version)
    },
    [refreshSaved],
  )
  const restored = useCallback(
    (version: number) => {
      setDesignerSave(null)
      refreshSaved(version)
    },
    [refreshSaved],
  )
  const designing = designable && designerView !== 'closed'
  const surface = useDiagramEditor({
    api,
    show,
    head,
    shown,
    editing,
    cardEdit,
    mayEdit,
    isOwner,
    canActivate: onActivate !== undefined,
    onSaved: finish,
    onActivate: workflowState(show).kind === 'paused' ? undefined : onActivate,
    onEditAsYaml: setYamlStart,
    clearedStep,
    designing: designing && head !== null,
    onDesignerProposed: showDraft,
    onDesignerSaved: designerSaved,
    backdrop,
  })
  const dirty = surface.dirty
  useEffect(() => setHeld(dirty), [dirty])
  const focusStep = surface.focusStep
  useEffect(() => {
    if (clearedStep !== null && focusStep?.name !== clearedStep) setClearedStep(null)
  }, [clearedStep, focusStep])
  const about = focusStep && focusStep.name !== clearedStep ? focusStep : null
  const aboutName = about?.name ?? null
  const clearAbout = useCallback(() => setClearedStep(aboutName), [aboutName])
  const onDesignerMessage = surface.onDesignerMessage
  const takesProposals = surface.live || (designing && head !== null)
  const designerSurface = useMemo(
    () =>
      designable && !inRuns
        ? { onMessage: onDesignerMessage, about, onAboutCleared: clearAbout, ready: takesProposals }
        : null,
    [designable, inRuns, onDesignerMessage, about, clearAbout, takesProposals],
  )
  useDesignerSurface(designerSurface)
  const drawn = surface.definition
  const appNames = useServiceAppNames(client, show.instance === true)
  const actions = surface.actions
  const actionTitles = useMemo(
    () => new Map([...actions].map(([name, action]) => [name, action.title])),
    [actions],
  )
  const steps = useMemo(
    () => (drawn ? summarizeSteps(drawn, { appNames, actionTitles }) : []),
    [drawn, appNames, actionTitles],
  )
  const choose = useCallback(
    (next: number, dropRun: boolean) => {
      setPick({ version: next, basis })
      if (!dropRun) return
      setChosenRun(null)
      const { pathname, searchStr } = router.state.location
      const params = new URLSearchParams(searchStr)
      if (!params.has('run')) return
      params.delete('run')
      const rest = params.toString()
      void router.navigate({ href: rest ? `${pathname}?${rest}` : pathname, replace: true })
    },
    [basis, router],
  )
  const selectStep = surface.selectStep
  const stepKnown = stepParam !== null && steps.some((step) => step.name === stepParam)
  const [stepTaken, setStepTaken] = useState<string | null>(null)
  const shownVersion = shown?.version ?? null
  useEffect(() => {
    if (!stepKnown || stepParam === null || stepTaken === stepParam) return
    if (runPicked || yamlStart !== null) return
    if (askedVersion !== null && shownVersion !== askedVersion) return
    setStepTaken(stepParam)
    selectStep(stepParam)
  }, [
    stepKnown,
    stepParam,
    runPicked,
    yamlStart,
    askedVersion,
    shownVersion,
    selectStep,
    stepTaken,
  ])
  const plain = useMemo(
    () => (definition ? diagramModel(definition, { actions, appNames }) : null),
    [definition, actions, appNames],
  )
  const openRunPage = useCallback(
    (runId: string) => void router.navigate({ href: workflowRunHref(id, runId, show.instance) }),
    [router, id, show.instance],
  )
  const leaveRun = useCallback(() => {
    toast.error('That run belongs to another workflow. Open it from that workflow.')
    void router.navigate({ href: workflowRunsHref(id, show.instance), replace: true })
  }, [router, id, show.instance])
  const changeStep = useMemo(
    () =>
      mayEdit && editsHead && !narrow
        ? {
            has: (key: string) => steps.some((step) => step.name === key),
            open: (key: string) => {
              if (inRuns)
                toDesign({ step: key, ...(head !== null ? { version: String(head) } : {}) })
              else selectStep(key)
            },
          }
        : undefined,
    [mayEdit, editsHead, narrow, steps, inRuns, toDesign, selectStep, head],
  )
  if (yamlStart) {
    return (
      <DefinitionEditor
        api={api}
        show={show}
        start={yamlStart}
        canActivate={onActivate !== undefined}
        onCancel={() => setYamlStart(null)}
        onSaved={finish}
        onEditInDiagram={(start) => {
          setYamlStart(null)
          surface.restart(start)
        }}
      />
    )
  }
  if (wanted === null) {
    return (
      <>
        <StateView
          state="empty"
          message="This workflow has no saved version yet, so there is nothing to draw."
        />
      </>
    )
  }
  const newer = !mayEdit && active !== null && head !== null && head > active && wanted === active
  const picker = (
    <>
      {choices.length > 1 && (
        <div className="tw:flex tw:flex-col tw:gap-1">
          <Label htmlFor={selectId}>Definition shown</Label>
          <Select
            id={selectId}
            items={choices.map((entry) => ({ value: String(entry.value), label: entry.label }))}
            value={String(wanted)}
            disabled={dirty}
            aria-describedby={dirty ? heldId : undefined}
            onValueChange={(value) => choose(Number(value), true)}
          />
          {dirty && (
            <HeldHint id={heldId}>Save or cancel your changes to show another version.</HeldHint>
          )}
        </div>
      )}
      {newer && (
        <Note
          tone="neutral"
          action={{ label: `Show version ${head}`, onClick: () => choose(head, true) }}
        >
          {`Version ${head} is newer than the active version.`}
        </Note>
      )}
    </>
  )
  const reason = trashed
    ? 'This workflow is in the trash, so it cannot be changed.'
    : !canEdit
      ? readerReason(show)
      : head === null
        ? null
        : !editsHead
          ? `Changes start from the newest version, version ${head}.`
          : narrow
            ? NARROW_EDIT
            : null
  const runView = runPicked && runParam !== null
  const editFrame = (body: ReactNode) => {
    const header = surface.header
    const newestAction =
      mayEdit && !onHead && head !== null ? (
        <IconButton
          variant="secondary"
          label={narrow ? `Show version ${head}` : `Show version ${head} and change it`}
          onClick={() => choose(head, true)}
        >
          {narrow ? 'Show the newest version' : 'Edit the newest version'}
        </IconButton>
      ) : undefined
    return (
      <div ref={surface.frame} className="tw:flex tw:flex-col">
        <div ref={setAbove} className="tw:flex tw:flex-col tw:gap-3 tw:pb-4 tw:empty:hidden">
          {!header && !runView && (reason || newestAction) && (
            <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-3">
              {reason && <p className="tw:m-0 tw:text-sm">{reason}</p>}
              {newestAction}
            </div>
          )}
          {header ? (
            <SectionCard
              id="workflow-diagram"
              title={header.title}
              badges={header.badges}
              description={header.description}
              actions={header.actions}
              divider={false}
            >
              {surface.lead}
            </SectionCard>
          ) : null}
        </div>
        <div className="tw:min-w-0">{body}</div>
      </div>
    )
  }
  let content: ReactNode
  if (runView) {
    content = (
      <RunDetail
        key={runParam}
        api={api}
        show={show}
        runId={runParam}
        isOwner={isOwner}
        canStartRuns={canStartRuns}
        onBack={showDraft}
        onOpen={openRunPage}
        onForeign={leaveRun}
        onShowVersion={(next) => toDesign({ version: String(next) })}
        picker={runPicker}
        embedded
        renderDiagram={(_definition, _version, focus) =>
          editFrame(
            <RunOverlayDiagram
              focus={focus}
              api={api}
              show={show}
              version={wanted}
              plain={plain ?? NO_MODEL}
              plainSelected={null}
              onPlainOpen={NOTHING}
              onShowVersion={(next) => choose(next, false)}
              chosen={runParam}
              versionNote={false}
              actions={actions}
              changeStep={changeStep}
              stepEdit={cardEdit ? surface.stepEdit : undefined}
              editReason={reason}
            />,
          )
        }
      />
    )
  } else if (backdrop !== undefined && surface.live) {
    content = editFrame(surface.body)
  } else if (!surface.live && !cardEdit && !loaded && fetched.isPending) {
    content = <StateView state="loading" message="Loading the definition…" />
  } else if (!surface.live && !cardEdit && !loaded && fetched.isError) {
    content = (
      <LoadFailed what="the definition" query={fetched} reason={workflowError(fetched.error)} />
    )
  } else if (!surface.live && !cardEdit && !shown) {
    content = <StateView state="empty" message="This version has no definition to draw." />
  } else {
    content = (
      <>
        {editFrame(surface.body)}
        <SectionCard id="workflow-steps" title="Steps as a list" collapsible="closed">
          <FactList
            facts={steps.map((step) => ({
              label: step.path,
              value: collectionOf(step) ? (
                <>
                  {step.line} <CollectionName api={api} id={collectionOf(step)!} />
                </>
              ) : isOwner && !dirty && step.call === RECIPIENTS ? (
                <>
                  {step.line}{' '}
                  <Button
                    type="button"
                    variant="secondary"
                    size="small"
                    onClick={() => setPreviewing(step.name)}
                  >
                    Preview recipients
                  </Button>
                </>
              ) : (
                step.line
              ),
              id: stepAnchor(step.path),
              title: step.exact || undefined,
            }))}
            layout="properties"
            label="Steps as a list"
          />
        </SectionCard>
      </>
    )
  }
  return (
    <div className="tw:flex tw:flex-col">
      <div className="tw:flex tw:min-w-0 tw:flex-1 tw:flex-col tw:gap-6">
        {saved !== null && saved !== active && saved !== activating && (
          <SavedVersionNote
            show={show}
            version={saved}
            canActivate={onActivate !== undefined}
            onActivate={onActivate}
            blockedReason={blockedReason}
            onDismiss={() => setSaved(null)}
          />
        )}
        {designing && designerSave !== null && designerSave === listed && (
          <UndoControl api={api} show={show} onRestored={restored} />
        )}
        {!runView && backdrop === undefined && picker}
        {content}
        {surface.dialogs}
        {previewing !== null ? (
          <RecipientsPreviewDialog
            open
            client={client}
            workflowId={id}
            step={previewing}
            version={version?.version_number ?? null}
            onClose={() => setPreviewing(null)}
          />
        ) : null}
      </div>
    </div>
  )
}
