import { useRouter, useRouterState } from '@tanstack/react-router'
import { Button, Label, Select } from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useId, useMemo, useState, type ReactNode } from 'react'
import { FactList, IconButton, Note, StateView, useNarrow, type Fact } from '../../patterns'
import { SectionCard } from '../../patterns/SectionCard'
import type { ApiClient } from '../../api/client'
import { workflowsApi } from './api'
import { diagramModel, stepAnchor } from './diagram'
import { DefinitionEditor, type EditStart } from './DefinitionEditor'
import {
  DOCK_CLOSED_ROOM,
  DesignerBubble,
  dockHeight,
  type DesignerQuestion,
  type DesignerView,
} from './DesignerBubble'
import { useDesignerDock, useRoomWidth } from './designerDock'
import { ALL_OF, DEFINITION_KEY, LIST_KEY, READINESS_ALL, SHOW_KEY } from './keys'
import { versionChoices } from './runVersion'
import { workflowError } from './errors'
import { RecipientsPreviewDialog } from './RecipientsPreview'
import { HeldHint } from './HeldHint'
import { useServiceAppNames } from './ServiceJobPicker'
import { CollectionName, NO_RUN, RunOverlayDiagram } from './RunOverlay'
import { APP_JOB, countSteps, summarizeSteps, triggerText, type StepSummary } from './present'
import type { Definition, WorkflowShow } from './types'
import { pluralWord, pluralize } from '../../patterns/pluralize'
import { useDiagramEditor } from './editor/DiagramEditor'
import { SavedVersionNote } from './SavedVersionNote'
import { UndoControl } from './UndoControl'

export interface DesignerRequest {
  text: string | null
  send?: boolean
}

function text(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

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
  'Editing in the diagram needs a wider screen. Use the designer chat or the Definition tab instead.'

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
  designerRequest = null,
  onDesignerRequestTaken,
  onActivate,
  blockedReason,
}: {
  show: WorkflowShow
  api: ApiClient
  viewerId?: string
  canEdit?: boolean
  designable?: boolean
  designerRequest?: DesignerRequest | null
  onDesignerRequestTaken?: () => void
  onActivate?: (version: number) => void
  blockedReason?: (version: number) => string | undefined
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
  const listed = show.versions[0]?.version_number ?? show.version?.version_number ?? null
  const head = saved !== null && (listed === null || saved > listed) ? saved : listed
  const active = show.active_version ?? null
  const basis = `${active}:${head}`
  const [pick, setPick] = useState<{ version: number; basis: string } | null>(null)
  const narrow = useNarrow()
  const [yamlStart, setYamlStart] = useState<EditStart | null>(null)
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
  const search = useRouterState({ select: (state) => state.location.search }) as Record<
    string,
    unknown
  >
  const fromUrl = typeof search.run === 'string' && search.run !== ''
  const [selected, setSelected] = useState<string | null>(null)
  const [chosenRun, setChosenRun] = useState<string | null>(null)
  const trashed = show.artifact_status === 'trashed'
  const mayEdit = canEdit && !trashed && head !== null
  const onHead = wanted !== null && wanted === head
  const editHere = mayEdit && onHead
  const overlay = show.can_manage === true || fromUrl
  const runPicked = overlay && (chosenRun !== null ? chosenRun !== NO_RUN : fromUrl)
  const editing = editHere && !narrow && !runPicked && yamlStart === null
  const finish = (next: number) => {
    setYamlStart(null)
    setSaved(next)
    setSelected(null)
    setPick({ version: next, basis: `${active}:${next}` })
  }
  const [designer, setDesigner] = useState<{
    view: DesignerView
    ask: DesignerQuestion | null
    firstAsk: string | null
  }>({ view: 'closed', ask: null, firstAsk: null })
  const openDesigner = useCallback(
    (text: string | null) =>
      setDesigner((prev) => ({
        ...prev,
        view: 'open',
        ask: text ? { text, seq: (prev.ask?.seq ?? 0) + 1 } : prev.ask,
      })),
    [],
  )
  const dropFirstAsk = useCallback(
    () => setDesigner((prev) => (prev.firstAsk === null ? prev : { ...prev, firstAsk: null })),
    [],
  )
  useEffect(() => {
    if (!designerRequest) return
    onDesignerRequestTaken?.()
    if (!designable) return
    const { text, send } = designerRequest
    if (send && text) setDesigner((prev) => ({ ...prev, view: 'open', firstAsk: text }))
    else openDesigner(text)
  }, [designerRequest, designable, onDesignerRequestTaken, openDesigner])
  const minimizeDesigner = useCallback(
    () => setDesigner((prev) => ({ ...prev, view: 'minimized' })),
    [],
  )
  const closeDesigner = useCallback(
    () => setDesigner({ view: 'closed', ask: null, firstAsk: null }),
    [],
  )
  const [roomRef, room] = useRoomWidth()
  const [dockLayout, setDockLayout] = useDesignerDock(room)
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
  const designing = designable && designer.view !== 'closed'
  const surface = useDiagramEditor({
    api,
    show,
    head,
    shown,
    editing,
    mayEdit,
    isOwner,
    canActivate: onActivate !== undefined,
    onSaved: finish,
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
  const docked = designable && !narrow && surface.dock !== null
  const sideOpen = docked && dockLayout.placement === 'right' && designer.view === 'open'
  const dockRoom = designer.view === 'open' ? dockHeight(dockLayout) : DOCK_CLOSED_ROOM
  const reserveDockRoom = useCallback(
    (element: HTMLDivElement | null) => element?.style.setProperty('height', dockRoom),
    [dockRoom],
  )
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
  const bubble = designable ? (
    <DesignerBubble
      artifactId={id}
      view={designer.view}
      ask={designer.ask}
      firstAsk={designer.firstAsk}
      onFirstAskDropped={dropFirstAsk}
      onOpen={() => openDesigner(null)}
      onMinimize={minimizeDesigner}
      onClose={closeDesigner}
      onMessage={surface.onDesignerMessage}
      dock={surface.dock}
      layout={dockLayout}
      onLayout={setDockLayout}
      about={about}
      onAboutCleared={() => setClearedStep(about?.name ?? null)}
    />
  ) : null
  if (wanted === null) {
    return (
      <>
        <StateView
          state="empty"
          message="This workflow has no saved version yet, so there is nothing to draw."
        />
        {bubble}
      </>
    )
  }
  const choice = choices.find((entry) => entry.value === wanted)
  const label = choice?.label ?? `Version ${wanted}`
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
          : runPicked
            ? 'A run is shown; pick No run above the diagram to change the steps.'
            : narrow
              ? NARROW_EDIT
              : null
  let content: ReactNode
  if (!surface.live && !loaded && fetched.isPending) {
    content = <StateView state="loading" message="Loading the definition…" />
  } else if (!surface.live && !loaded && fetched.isError) {
    content = (
      <div className="tw:flex tw:flex-col tw:items-start tw:gap-2">
        <StateView state="failed" message={workflowError(fetched.error)} />
        <Button
          type="button"
          variant="secondary"
          size="small"
          onClick={() => void fetched.refetch()}
        >
          Try again
        </Button>
      </div>
    )
  } else if (!surface.live && !shown) {
    content = <StateView state="empty" message="This version has no definition to draw." />
  } else {
    const counts = countSteps(steps)
    const about: Fact[] = drawn
      ? [
          { label: 'Goal', value: text(drawn.goal) || '—' },
          { label: 'Starts', value: triggerText(drawn) },
          {
            label: 'Made of',
            value:
              show.instance === true
                ? serviceMadeOf(steps)
                : [
                    pluralize(counts.steps, 'step'),
                    pluralize(counts.agents, 'agent step'),
                    pluralize(counts.actions, 'action'),
                    pluralize(counts.people, 'person step'),
                  ].join(', '),
          },
        ]
      : []
    const description = drawn ? text(drawn.description) : ''
    const header = surface.header ?? {
      title: 'Workflow diagram',
      description: surface.live
        ? `${label}, drawn from its definition. Select a step or the start to change it, or + to add a step.`
        : `${label}, drawn from its definition. Select a step to see its details.${reason ? ` ${reason}` : ''}`,
      actions:
        mayEdit && !onHead && head !== null ? (
          <IconButton
            variant="secondary"
            label={`Show version ${head} and change it`}
            onClick={() => choose(head, true)}
          >
            Edit the newest version
          </IconButton>
        ) : undefined,
    }
    content = (
      <>
        {about.length > 0 && (
          <FactList facts={about} layout="properties" label="About this workflow" />
        )}
        {description && <p className="tw:m-0 tw:max-w-prose">{description}</p>}
        <div ref={surface.frame}>
          <SectionCard id="workflow-diagram" {...header}>
            {surface.lead}
            {overlay ? (
              <RunOverlayDiagram
                key={wanted}
                api={api}
                show={show}
                version={wanted}
                plain={plain}
                plainSelected={selected}
                onPlainOpen={open}
                onShowVersion={(next) => choose(next, false)}
                chosen={chosenRun}
                onChoose={setChosenRun}
                idle={surface.body}
                pickNewest={!editHere}
                locked={dirty}
                actions={actions}
              />
            ) : (
              surface.body
            )}
          </SectionCard>
        </div>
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
          label="What happens, in order"
        />
      </>
    )
  }
  return (
    <div
      ref={roomRef}
      className={sideOpen ? 'tw:flex tw:items-start tw:gap-4' : 'tw:flex tw:flex-col'}
    >
      <div className="tw:flex tw:min-w-0 tw:flex-1 tw:flex-col tw:gap-6">
        {saved !== null && saved !== active && (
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
        {docked && !sideOpen ? (
          <div ref={reserveDockRoom} aria-hidden className="tw:shrink-0" />
        ) : null}
      </div>
      {bubble}
    </div>
  )
}

function serviceMadeOf(steps: readonly StepSummary[]): string {
  if (steps.length === 0) return 'No steps yet'
  const jobs = steps.filter((step) => step.call === APP_JOB).length
  if (jobs === steps.length)
    return `${pluralize(steps.length, 'step')}: ${pluralWord(steps.length, 'it runs', 'each runs')} an app job`
  return `${pluralize(steps.length, 'step')}, ${pluralize(jobs, 'app job')}`
}
