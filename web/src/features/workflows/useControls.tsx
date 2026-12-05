import { Button, ButtonInline, FormGroup, Label, Textarea } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useRouter } from '@tanstack/react-router'
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { ConfirmAction, Note, pluralize } from '../../patterns'
import { toast } from '../../patterns/toast'
import { workflowsApi } from './api'
import { workflowPage, workflowRunHref } from './paths'
import { usePauseResume } from './usePauseResume'
import { isActiveChanged, isNotReady, notReadyBlockers, workflowError } from './errors'
import {
  ACTIVATION_VERSION_KEY,
  ALL_OF,
  LIST_KEY,
  READINESS_ALL,
  READINESS_KEY,
  RUNS_KEY,
  RUNS_PAGE,
} from './keys'
import {
  activationConsequences,
  activationHeadline,
  openRunsWarning,
  otherChangesText,
  stepChangeText,
} from './activationCopy'
import { ActivationDataReach } from './ActivationDataReach'
import { dataReach, parseDisclosures } from './activationSummary'
import { allStepNames, canResume, pauseReasonText, stepTitles, type WorkflowState } from './present'
import { CheckFix } from './ReadinessFix'
import { blockingProblems, checksNeedAttention, groupChecks, isBlocking } from './readiness'
import type { Disclosure, WorkflowCheck, WorkflowReadiness, WorkflowShow } from './types'

export type Role = 'owner' | 'deputy' | 'admin' | 'none'

export type InstanceOperation =
  | 'activate'
  | 'deactivate'
  | 'pause'
  | 'resume'
  | 'start_run'
  | 'test_run'
  | 'save_version'
  | 'grant_job'

export function roleOf(show: WorkflowShow | undefined, viewerId: string | null): Role {
  if (show?.owner_user_id && show.owner_user_id === viewerId) return 'owner'
  if (show?.deputy_view || show?.viewer_is_deputy) return 'deputy'
  if (show?.instance && (show.instance_operations ?? []).length > 0) return 'admin'
  return 'none'
}

export function mayOperate(
  show: WorkflowShow | undefined,
  role: Role,
  operation: InstanceOperation,
): boolean {
  if (role === 'owner') return true
  return role === 'admin' && (show?.instance_operations ?? []).includes(operation)
}

export function disclosuresOf(readiness: WorkflowReadiness | undefined): Disclosure[] {
  return parseDisclosures(readiness?.disclosure)
}

export const NOTE_LIMIT = 500

export function noteLength(text: string): number {
  return Array.from(text).length
}

export function changesSummary(changes: WorkflowReadiness['changes']): string | null {
  if (!changes || changes.against_version == null) return null
  if (changes.steps.length === 0 && changes.other.length === 0)
    return 'Same as the active version: no step changes.'
  return `What changes compared with the active version ${changes.against_version}`
}

function acknowledgementsAfterTick(
  ids: readonly string[],
  on: boolean,
): { acknowledged: ReadonlySet<string>; unticked: ReadonlySet<string> } {
  return on
    ? { acknowledged: new Set(ids), unticked: new Set() }
    : { acknowledged: new Set(), unticked: new Set(ids) }
}

function carriedConfirmationText(
  activeVersion: number | null,
  required: readonly Disclosure[],
  confirmedBefore: ReadonlySet<string>,
  names: ReadonlyMap<string, string>,
): string | null {
  if (activeVersion === null || required.length === 0) return null
  const fresh = required.filter((item) => !confirmedBefore.has(item.id))
  if (fresh.length === 0) return `You confirmed this when version ${activeVersion} was activated.`
  if (fresh.length === required.length) return null
  const named = fresh.map((item) => names.get(item.id))
  const what = named.every((name): name is string => name !== undefined)
    ? named.join(', ')
    : pluralize(fresh.length, 'place')
  return `New since version ${activeVersion} was activated: ${what}.`
}

interface ActivationRequest {
  version: number
  acknowledged: string[]
  note: string
  expectedActive: string | null
}

export interface WorkflowControls {
  canActivate: boolean
  activateLabel: string
  activateBlockedReason: string | undefined
  activateChecking: boolean
  blockingCount: number
  readinessFailed: boolean
  checks: WorkflowCheck[]
  canRecheck: boolean
  recheck: () => void
  canDeactivate: boolean
  canPause: boolean
  canResume: boolean
  busy: boolean
  activate: (version?: number) => void
  versionBlockedReason: (version: number) => string | undefined
  deactivate: () => void
  pause: () => void
  resume: () => void
  dialogs: ReactNode
}

export function useWorkflowControls(
  api: ApiClient,
  show: WorkflowShow | undefined,
  state: WorkflowState,
  role: Role,
): WorkflowControls {
  const client = useMemo(() => workflowsApi(api), [api])
  const router = useRouter()
  const queryClient = useQueryClient()
  const id = show?.artifact_id ?? ''
  const [activating, setActivating] = useState(false)
  const [deactivating, setDeactivating] = useState(false)
  const [acknowledged, setAcknowledged] = useState<ReadonlySet<string>>(new Set())
  const [unticked, setUnticked] = useState<ReadonlySet<string>>(new Set())
  const [problem, setProblem] = useState<string | undefined>()
  const [target, setTarget] = useState<number | null>(null)
  const [note, setNote] = useState('')
  const [noteOpen, setNoteOpen] = useState(false)
  const noteRef = useRef<HTMLTextAreaElement>(null)
  const [refused, setRefused] = useState<WorkflowCheck[]>([])
  const [needsRecheck, setNeedsRecheck] = useState(false)
  const [probeReport, setProbeReport] = useState<WorkflowReadiness | null>(null)
  const [rechecking, setRechecking] = useState(false)
  const [dialogLoaded, setDialogLoaded] = useState(false)
  const [recheckError, setRecheckError] = useState<string | undefined>()
  const generation = useRef(0)
  const [baselineChanged, setBaselineChanged] = useState(false)
  const [seenBaseline, setSeenBaseline] = useState<string | null | undefined>(undefined)
  const latest = show?.versions[0]?.version_number ?? show?.version?.version_number ?? null

  const readiness = useQuery({
    queryKey: READINESS_KEY(id, false, latest),
    queryFn: () => client.readiness(id, false, latest),
    enabled: (activating || mayOperate(show, role, 'activate')) && id !== '' && latest !== null,
  })
  const dialogReadiness = useQuery({
    queryKey: READINESS_KEY(id, false, target),
    queryFn: () => client.readiness(id, false, target),
    enabled: activating && id !== '' && target !== null,
  })
  const targetShown = target !== null && show?.version?.version_number === target
  const targetFetched = useQuery({
    queryKey: ACTIVATION_VERSION_KEY(id, target),
    queryFn: () => client.show(id, target),
    enabled: activating && id !== '' && target !== null && !targetShown,
  })
  const targetDefinition = targetShown
    ? show?.version?.definition
    : targetFetched.data?.version?.definition
  const activeNumber = show?.active_version ?? null
  const activeShown = activeNumber !== null && show?.version?.version_number === activeNumber
  const activeFetched = useQuery({
    queryKey: ACTIVATION_VERSION_KEY(id, activeNumber),
    queryFn: () => client.show(id, activeNumber),
    enabled: activating && id !== '' && activeNumber !== null && !activeShown,
  })
  const activeDefinition = activeShown
    ? show?.version?.definition
    : activeFetched.data?.version?.definition
  const openRuns = useQuery({
    queryKey: [...RUNS_KEY(id), 'open', activeNumber] as const,
    queryFn: () => client.openLiveRuns(id, activeNumber as number),
    enabled: activating && id !== '' && activeNumber !== null,
  })
  const openWarning = openRunsWarning(activeNumber, openRuns.data ?? [], RUNS_PAGE)
  const baseline = dialogReadiness.data
    ? (dialogReadiness.data.current_activation_id ?? null)
    : undefined
  useEffect(() => {
    if (baseline === undefined) return
    if (seenBaseline !== undefined && seenBaseline !== baseline) {
      setAcknowledged(new Set())
      setUnticked(new Set())
      setNote('')
      setBaselineChanged(true)
    }
    setSeenBaseline(baseline)
  }, [baseline, seenBaseline])
  useEffect(() => {
    if (noteOpen) noteRef.current?.focus()
  }, [noteOpen])
  const titles = useMemo(() => {
    const present = new Set(allStepNames(targetDefinition))
    const out = new Map(stepTitles(targetDefinition))
    for (const [name, title] of stepTitles(activeDefinition))
      if (!present.has(name)) out.set(name, title)
    return out
  }, [activeDefinition, targetDefinition])
  const judged = probeReport ?? dialogReadiness.data
  const required = disclosuresOf(judged)
  const reach = dataReach(required, titles)
  const confirmedBefore = new Set(
    activating && role === 'owner' && show?.needs_reactivation !== true
      ? (judged?.reusable_acknowledgements ?? [])
      : [],
  )
  const ticked = (itemId: string) =>
    acknowledged.has(itemId) || (confirmedBefore.has(itemId) && !unticked.has(itemId))
  const tickAll = (on: boolean) => {
    const next = acknowledgementsAfterTick(
      required.map((item) => item.id),
      on,
    )
    setAcknowledged(next.acknowledged)
    setUnticked(next.unticked)
  }
  const carry = carriedConfirmationText(
    activeNumber,
    required,
    confirmedBefore,
    new Map((reach?.places ?? []).map((place) => [place.key, place.name])),
  )
  const changes = judged?.changes
  const dialogBlocking = groupChecks((judged?.checks ?? []).filter(isBlocking))
  const shownBlockers = refused.length > 0 ? groupChecks(refused) : dialogBlocking
  const blockingCount = blockingProblems(readiness.data)
  const watching = mayOperate(show, role, 'activate') && latest !== null
  const activateChecking = watching && readiness.isFetching
  const readinessFailed = watching && readiness.isError
  const activateBlockedReason = !watching
    ? undefined
    : readiness.isError
      ? 'Could not check readiness - try again'
      : blockingCount > 0
        ? checksNeedAttention(blockingCount)
        : undefined
  const recheck = () => {
    void queryClient.invalidateQueries({ queryKey: READINESS_ALL(id) })
  }

  const refresh = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: ALL_OF(id) }),
      queryClient.invalidateQueries({ queryKey: LIST_KEY }),
    ])

  const activate = useMutation({
    mutationFn: (request: ActivationRequest) =>
      client.activate(
        id,
        request.version,
        request.acknowledged,
        request.note,
        request.expectedActive,
      ),
    onSuccess: (result) => {
      setActivating(false)
      setAcknowledged(new Set())
      setUnticked(new Set())
      setNote('')
      setNoteOpen(false)
      setSeenBaseline(undefined)
      setProblem(undefined)
      resetRecovery()
      setBaselineChanged(false)
      toast.success(`Version ${result.version_number} is active`)
      return refresh()
    },
    onError: (error: unknown, request) => {
      const blockers = notReadyBlockers(error)
      setRefused(blockers)
      if (isNotReady(error)) setNeedsRecheck(true)
      setProblem(
        blockers.length > 0
          ? `Activation was refused: ${checksNeedAttention(groupChecks(blockers).length)}.`
          : workflowError(error),
      )
      if (isActiveChanged(error))
        void queryClient.invalidateQueries({ queryKey: READINESS_KEY(id, false, request.version) })
    },
  })
  const deactivate = useMutation({
    mutationFn: () => client.deactivate(id),
    onSuccess: () => {
      setDeactivating(false)
      toast.success('Deactivated. The saved versions are kept.')
      return refresh()
    },
    onError: (error: unknown) => {
      setDeactivating(false)
      toast.error(workflowError(error))
    },
  })
  const pausing = usePauseResume(api)

  const paused = state.kind === 'paused'
  const hasVersion = latest !== null
  const canActivate =
    mayOperate(show, role, 'activate') &&
    hasVersion &&
    !paused &&
    (show?.active_version !== latest || show?.needs_reactivation === true)
  const canDeactivate = mayOperate(show, role, 'deactivate') && show?.active_version != null
  const canPause = (role === 'deputy' || mayOperate(show, role, 'pause')) && state.kind === 'active'
  const canResumeNow =
    role === 'admin'
      ? paused && mayOperate(show, role, 'resume')
      : canResume(state, show?.paused ? show.paused.reason : null, role)
  const allAcknowledged = required.every((item) => ticked(item.id))
  const noteText = note.trim()
  const noteChars = noteLength(noteText)
  const noteValid = noteChars <= NOTE_LIMIT
  const returning = target !== null && show?.active_version != null && target < show.active_version
  const verb = returning ? 'Return to' : 'Activate'
  const targetLabel = `${verb} version ${target ?? ''}`

  const versionBlockedReason = (version: number): string | undefined =>
    paused
      ? 'paused'
      : show?.active_version === version && show.needs_reactivation !== true
        ? 'already active'
        : undefined

  const resetRecovery = () => {
    generation.current += 1
    setRefused([])
    setNeedsRecheck(false)
    setProbeReport(null)
    setRechecking(false)
    setRecheckError(undefined)
  }

  const open = (version?: number) => {
    setTarget(version ?? latest)
    setSeenBaseline(undefined)
    setNote('')
    setNoteOpen(false)
    setAcknowledged(new Set())
    setUnticked(new Set())
    setProblem(undefined)
    resetRecovery()
    setBaselineChanged(false)
    setDialogLoaded(false)
    setActivating(true)
  }
  const close = () => {
    setActivating(false)
    setDialogLoaded(false)
    setProblem(undefined)
    resetRecovery()
    setBaselineChanged(false)
    setAcknowledged(new Set())
    setUnticked(new Set())
    setNote('')
    setNoteOpen(false)
    setSeenBaseline(undefined)
  }
  const checkAgain = () => {
    generation.current += 1
    const mine = generation.current
    setRechecking(true)
    setNeedsRecheck(true)
    setRecheckError(undefined)
    void queryClient.invalidateQueries({ queryKey: READINESS_KEY(id, false, target) })
    void client
      .readiness(id, true, target)
      .then((report) => {
        if (generation.current !== mine) return
        setProbeReport(report)
        setRefused([])
        setProblem(undefined)
        setNeedsRecheck(false)
        setRechecking(false)
      })
      .catch((error: unknown) => {
        if (generation.current !== mine) return
        setRecheckError(workflowError(error))
        setRechecking(false)
      })
  }
  const targetPending = !targetShown && targetFetched.isPending
  const activePending = activeNumber !== null && !activeShown && activeFetched.isPending
  const openRunsPending = activeNumber !== null && openRuns.isPending
  const consequencesLoading = target !== null && (targetPending || activePending || openRunsPending)
  const dialogPending =
    target !== null && ((dialogReadiness.isPending && probeReport === null) || consequencesLoading)
  useEffect(() => {
    if (activating && !dialogPending) setDialogLoaded(true)
  }, [activating, dialogPending])
  const dialogLoading = activating && !dialogLoaded && dialogPending
  const consequencesFailed = targetFetched.isError || activeFetched.isError
  const failedVersion = targetFetched.isError ? target : activeNumber
  const consequences = activationConsequences(activeNumber, targetDefinition, activeDefinition)
  const changesHeading = changesSummary(changes)
  const readinessFailedHere = dialogReadiness.isError && probeReport === null
  const readinessPending =
    (!dialogReadiness.isSuccess && probeReport === null) || dialogReadiness.isFetching
  const confirmBlockedReason = rechecking
    ? 'Checking again…'
    : needsRecheck
      ? 'Check again before activating.'
      : shownBlockers.length > 0
        ? `This version cannot be activated yet: ${checksNeedAttention(shownBlockers.length)}.`
        : readinessFailedHere
          ? 'Could not check readiness - try again.'
          : readinessPending
            ? 'Checking whether this version is ready…'
            : !allAcknowledged
              ? 'Confirm where data goes first.'
              : !noteValid
                ? `Shorten the note to ${NOTE_LIMIT} characters.`
                : undefined
  const noteId = `workflow-activation-note-${id}`
  const dialogs = (
    <>
      <ConfirmAction
        open={activating}
        title={`${targetLabel}?`}
        body={activationHeadline({
          returning,
          instance: show?.instance === true,
          target: targetDefinition,
        })}
        confirmLabel={targetLabel}
        busyLabel="Activating…"
        busy={activate.isPending}
        loading={dialogLoading ? 'Checking whether this version is ready…' : undefined}
        confirmDisabled={confirmBlockedReason !== undefined}
        confirmDisabledReason={confirmBlockedReason}
        tone="primary"
        error={
          recheckError ??
          problem ??
          (dialogReadiness.isError && probeReport === null
            ? workflowError(dialogReadiness.error)
            : undefined)
        }
        onCancel={close}
        onConfirm={() =>
          activate.mutate({
            version: target as number,
            acknowledged: required.flatMap((item) => (ticked(item.id) ? [item.id] : [])),
            note: noteText,
            expectedActive: baseline ?? null,
          })
        }
      >
        {baselineChanged && (
          <Note tone="warn" heading="The active version changed; review again">
            Someone activated another version while this was open. Your confirmations and note were
            cleared; read the changes below and confirm again.
          </Note>
        )}
        {(shownBlockers.length > 0 ||
          problem !== undefined ||
          needsRecheck ||
          recheckError !== undefined ||
          readinessFailedHere) && (
          <div>
            <Button
              type="button"
              variant="secondary"
              size="small"
              disabled={rechecking}
              onClick={checkAgain}
            >
              {rechecking ? 'Checking…' : 'Check again'}
            </Button>
          </div>
        )}
        {shownBlockers.length > 0 && (
          <div className="tw:flex tw:flex-col tw:gap-1 tw:text-sm">
            <p className="tw:m-0 tw:font-semibold">This version cannot be activated yet</p>
            <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-2 tw:p-0">
              {shownBlockers.map((check) => (
                <li key={`${check.code}-${check.subject ?? ''}-${check.path}`}>
                  <CheckFix check={check} onAction={close} />
                </li>
              ))}
            </ul>
          </div>
        )}
        {changes && changesHeading && (
          <div className="tw:flex tw:flex-col tw:gap-1 tw:text-sm">
            <p className="tw:m-0 tw:font-semibold">{changesHeading}</p>
            {(changes.steps.length > 0 || changes.other.length > 0) && (
              <ul className="tw:m-0 tw:pl-5">
                {changes.steps.map((item) => (
                  <li key={item.name}>{stepChangeText(item, titles)}</li>
                ))}
                {changes.other.length > 0 && <li>{otherChangesText(changes.other)}</li>}
              </ul>
            )}
          </div>
        )}
        {openWarning && (
          <Note
            heading={openWarning.heading}
            items={openWarning.items.map((item) => ({
              id: item.id,
              tone: item.id === 'rest' ? ('neutral' as const) : ('warn' as const),
              title: item.title,
              detail: item.detail,
              action: {
                label: item.label,
                onClick: () => {
                  close()
                  void router.navigate({
                    href:
                      item.id === 'rest'
                        ? `${workflowPage(id, show?.instance)}?tab=runs&mode=live&status=running,needs_you`
                        : workflowRunHref(id, item.id, show?.instance),
                  })
                },
              },
            }))}
          >
            {openWarning.footer}
          </Note>
        )}
        {consequencesLoading ? (
          <p className="tw:m-0 tw:text-sm">Checking what changes…</p>
        ) : consequencesFailed ? (
          <p className="tw:m-0 tw:text-sm">{`Could not load version ${failedVersion} to list what changes.`}</p>
        ) : (
          consequences.length > 0 && (
            <ul className="tw:m-0 tw:pl-5 tw:text-sm">
              {consequences.map((line) => (
                <li key={line}>{line}</li>
              ))}
            </ul>
          )
        )}
        {openRuns.isError && (
          <p className="tw:m-0 tw:text-sm">
            Could not check which runs are still open. Activating still ends every open run.
          </p>
        )}
        {required.length > 0 && (
          <ActivationDataReach
            reach={reach}
            items={required}
            checked={allAcknowledged}
            onCheckedChange={tickAll}
            carry={carry}
          />
        )}
        {noteOpen ? (
          <FormGroup>
            <Label htmlFor={noteId}>Why are you activating it? (optional)</Label>
            <FormGroup.Help>Everyone who can open this workflow sees this note.</FormGroup.Help>
            <Textarea
              ref={noteRef}
              id={noteId}
              minRows={2}
              maxRows={5}
              value={note}
              onValueChange={setNote}
            />
            <span className="tw:text-sm">{`${noteChars} / ${NOTE_LIMIT}`}</span>
          </FormGroup>
        ) : (
          <div>
            <ButtonInline onClick={() => setNoteOpen(true)}>
              Add a note to this activation
            </ButtonInline>
          </div>
        )}
      </ConfirmAction>
      <ConfirmAction
        open={deactivating}
        title="Deactivate this workflow?"
        body="Nothing runs until you activate a version again. Saved versions and the record of what already happened are kept."
        confirmLabel="Deactivate"
        busyLabel="Deactivating…"
        busy={deactivate.isPending}
        tone="danger"
        onCancel={() => setDeactivating(false)}
        onConfirm={() => deactivate.mutate()}
      />
    </>
  )

  return {
    canActivate,
    activateLabel:
      show?.active_version === latest
        ? `Activate version ${latest} again`
        : `Activate version ${latest}`,
    activateBlockedReason,
    activateChecking,
    blockingCount,
    readinessFailed,
    checks: readiness.data?.checks ?? [],
    canRecheck: watching,
    recheck,
    canDeactivate,
    canPause,
    canResume: canResumeNow,
    busy: pausing.busy,
    activate: open,
    versionBlockedReason,
    deactivate: () => setDeactivating(true),
    pause: () => pausing.pause(id),
    resume: () => pausing.resume(id),
    dialogs,
  }
}

const INSTANCE_PAUSE_WORDS: Record<string, string> = {
  owner_request: 'an admin paused it',
  failure_threshold: 'a run failed with an error an admin has to fix',
}

export function pausedNote(show: WorkflowShow): string | null {
  if (!show.paused) return null
  if (show.paused.deputy_name)
    return `Paused because ${show.paused.deputy_name} paused it as a deputy.`
  const why =
    (show.instance ? INSTANCE_PAUSE_WORDS[show.paused.reason] : undefined) ??
    pauseReasonText(show.paused.reason)
  return why ? `Paused because ${why}.` : 'Paused.'
}
