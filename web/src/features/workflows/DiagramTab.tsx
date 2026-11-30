import { useRouter, useRouterState } from '@tanstack/react-router'
import { Button, Label, Select } from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useId, useMemo, useState, type ReactNode } from 'react'
import { FactList, IconButton, LoadFailed, Note, StateView, useNarrow } from '../../patterns'
import { SectionCard } from '../../patterns/SectionCard'
import type { ApiClient } from '../../api/client'
import { workflowsApi } from './api'
import { diagramModel, stepAnchor } from './diagram'
import { DefinitionEditor, type EditStart } from './DefinitionEditor'
import { useDesignerSurface, useDesignerView } from './WorkflowDesigner'
import { ALL_OF, DEFINITION_KEY, LIST_KEY, READINESS_ALL, SHOW_KEY } from './keys'
import { versionChoices } from './runVersion'
import { RecipientsPreviewDialog } from './RecipientsPreview'
import { HeldHint } from './HeldHint'
import { useServiceAppNames } from './ServiceJobPicker'
import { NO_RUN, RunOverlayDiagram } from './RunOverlay'
import { CollectionName } from './StepFacts'
import { RunSwitch, type RunMode } from './RunSwitch'
import { hrefWithRun, newestRun, rememberedRun, rememberRun } from './runPick'
import { workflowPage, workflowRunDiagramHref, workflowRunHref } from './paths'
import { summarizeSteps, workflowState, type StepSummary } from './present'
import type { Definition, WorkflowRun, WorkflowShow } from './types'
import { useDiagramEditor } from './editor/DiagramEditor'
import { useHoldBelow } from './editor/holdInPlace'
import { SavedVersionNote } from './SavedVersionNote'
import { UndoControl } from './UndoControl'
import { workflowError } from './errors'

function reveal(anchor: string): void {
  const row = document.getElementById(anchor)
  if (!row) return
  const calm = window.matchMedia('(prefers-reduced-motion: reduce)').matches
  row.tabIndex = -1
  row.focus({ preventScroll: true })
  row.scrollIntoView({ block: 'center', behavior: calm ? 'auto' : 'smooth' })
}

const RECIPIENTS = 'agnes.recipients'
const NARROW_EDIT =
  'Editing in the diagram needs a wider screen. Use the designer chat or the Versions tab instead.'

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
  runs,
}: {
  show: WorkflowShow
  api: ApiClient
  viewerId?: string
  canEdit?: boolean
  designable?: boolean
  onActivate?: (version: number) => void
  blockedReason?: (version: number) => string | undefined
  runs?: readonly WorkflowRun[]
}) {
  const client = useMemo(() => workflowsApi(api), [api])
  const queryClient = useQueryClient()
  const [previewing, setPreviewing] = useState<string | null>(null)
  const isOwner = viewerId !== undefined && show.owner_user_id === viewerId
  const router = useRouter()
  const selectId = useId()
  const heldId = useId()
  const switchHeldId = useId()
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
  const [pick, setPick] = useState<{ version: number; basis: string } | null>(() =>
    search.panel === 'settings' && head !== null ? { version: head, basis } : null,
  )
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
  const fromUrl = typeof search.run === 'string' && search.run !== ''
  const [selected, setSelected] = useState<string | null>(null)
  const [chosenRun, setChosenRun] = useState<string | null>(null)
  const trashed = show.artifact_status === 'trashed'
  const mayEdit = canEdit && !trashed && head !== null
  const onHead = wanted !== null && wanted === head
  const editHere = mayEdit && onHead
  const overlay = fromUrl
  const runPicked = chosenRun !== null ? chosenRun !== NO_RUN : fromUrl
  const editorFree = editHere && !narrow && yamlStart === null
  const editing = editorFree && !runPicked
  const cardEdit = editorFree && runPicked
  const finish = (next: number, activating = false) => {
    setYamlStart(null)
    setSaved(next)
    setActivating(activating ? next : null)
    setSelected(null)
    setPick({ version: next, basis: `${active}:${next}` })
  }
  const designerView = useDesignerView()
  const [clearedStep, setClearedStep] = useState<string | null>(null)
  const showDraft = useCallback(() => {
    setChosenRun(NO_RUN)
    const { pathname, searchStr } = router.state.location
    const params = new URLSearchParams(searchStr)
    if (!params.has('run')) return
    params.delete('run')
    const rest = params.toString()
    void router.navigate({ href: rest ? `${pathname}?${rest}` : pathname, replace: true })
  }, [router])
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
  const live = surface.live
  const designerSurface = useMemo(
    () =>
      designable
        ? { onMessage: onDesignerMessage, about, onAboutCleared: clearAbout, ready: live }
        : null,
    [designable, onDesignerMessage, about, clearAbout, live],
  )
  useDesignerSurface(designerSurface)
  const drawn = surface.definition
  const appNames = useServiceAppNames(client, show.instance === true)
  const actions = surface.actions
  const actionTitles = useMemo(
    () => new Map([...actions].map(([name, action]) => [name, action.title])),
    [actions],
  )
  const plain = useMemo(
    () => diagramModel(drawn ?? {}, { appNames, actions }),
    [drawn, appNames, actions],
  )
  const steps = useMemo(
    () => (drawn ? summarizeSteps(drawn, { appNames, actionTitles }) : []),
    [drawn, appNames, actionTitles],
  )
  const open = useCallback(
    (stepId: string) => {
      const path = plain.info.get(stepId)?.path
      if (path === undefined) return
      setSelected(stepId)
      reveal(stepAnchor(path))
    },
    [plain],
  )
  const choose = useCallback(
    (next: number, dropRun: boolean) => {
      setPick({ version: next, basis })
      setSelected(null)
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
  const shownRunId = fromUrl && typeof search.run === 'string' ? search.run : null
  useEffect(() => {
    if (shownRunId !== null) rememberRun(id, shownRunId)
  }, [id, shownRunId])
  const switchRunId = shownRunId ?? rememberedRun(id) ?? newestRun(runs)?.id ?? null
  const switchRun = runs?.find((run) => run.id === switchRunId)
  const pickMode = (mode: RunMode) => {
    if (mode === 'design') {
      showDraft()
      return
    }
    if (switchRunId === null) return
    setChosenRun(null)
    const { pathname, searchStr } = router.state.location
    void router.navigate({ href: hrefWithRun(pathname, searchStr, switchRunId), replace: true })
  }
  const changeStep =
    mayEdit && onHead && !narrow
      ? {
          has: (key: string) => steps.some((step) => step.name === key),
          open: (key: string) => {
            showDraft()
            surface.selectStep(key)
          },
        }
      : undefined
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
        : !onHead
          ? `Changes start from the newest version, version ${head}.`
          : narrow
            ? NARROW_EDIT
            : null
  let content: ReactNode
  if (!surface.live && !cardEdit && !loaded && fetched.isPending) {
    content = <StateView state="loading" message="Loading the definition…" />
  } else if (!surface.live && !cardEdit && !loaded && fetched.isError) {
    content = (
      <LoadFailed what="the definition" query={fetched} reason={workflowError(fetched.error)} />
    )
  } else if (!surface.live && !cardEdit && !shown) {
    content = <StateView state="empty" message="This version has no definition to draw." />
  } else {
    const header = surface.header
    const newestAction =
      mayEdit && !onHead && head !== null ? (
        <IconButton
          variant="secondary"
          label={`Show version ${head} and change it`}
          onClick={() => choose(head, true)}
        >
          Edit the newest version
        </IconButton>
      ) : undefined
    content = (
      <>
        {show.deputy_view !== true && switchRunId !== null && (
          <div>
            <RunSwitch
              mode={runPicked ? 'run' : 'design'}
              run={switchRun}
              textHref={workflowRunHref(id, switchRunId, show.instance)}
              heldId={switchHeldId}
              held={dirty && !runPicked}
              onPick={pickMode}
              runs={runs}
              runHref={(runId) => workflowRunDiagramHref(id, runId, show.instance)}
              runsHref={`${workflowPage(id, show.instance)}?tab=runs`}
              designVersion={wanted ?? undefined}
              onShowVersion={(next) => choose(next, true)}
            />
          </div>
        )}
        <div ref={surface.frame} className="tw:flex tw:flex-col">
          <div ref={setAbove} className="tw:flex tw:flex-col tw:gap-3 tw:pb-4 tw:empty:hidden">
            {!header && (reason || newestAction) && (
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
          <div className="tw:min-w-0">
            {overlay ? (
              <RunOverlayDiagram
                api={api}
                show={show}
                version={wanted}
                plain={plain}
                plainSelected={selected}
                onPlainOpen={open}
                onShowVersion={(next) => choose(next, false)}
                chosen={chosenRun}
                versionNote={
                  show.deputy_view === true ||
                  switchRunId === null ||
                  switchRun?.definition_version == null
                }
                idle={surface.body}
                actions={actions}
                changeStep={changeStep}
                stepEdit={cardEdit ? surface.stepEdit : undefined}
                editReason={reason}
              />
            ) : (
              surface.body
            )}
          </div>
        </div>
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
        {picker}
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
