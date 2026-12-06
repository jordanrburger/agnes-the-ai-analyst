import { Button } from '@keboola/design'
import { ArrowLeftIcon } from '@keboola/design/icons'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useRouteContext, useRouter, useRouterState } from '@tanstack/react-router'
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { toast } from '../../patterns/toast'
import { workflowError } from './errors'
import { stopRunBody } from './RunDetail'
import { ApiError } from '../../api/errors'
import { forgetRun, newestRun, openRun, rememberRun, runToShow } from './runPick'
import { canCancel, isOpen } from './runs'
import { WaitingLine, runName, stopTitle } from './RunStrip'
import { useNow } from './useNow'
import {
  askAbout,
  askedStep,
  canDesign,
  designerRequested,
  takeFirstAsk,
  withoutDesigner,
} from './designer'
import { SERVICE_WORKFLOW, ServiceIcon } from './ServiceWorkflows'
import {
  SERVICE_WORKFLOWS_PAGE,
  workflowPage,
  workflowRunHref,
  workflowRunsHref,
  workflowVersionsHref,
} from './paths'
import { grantProblem } from './instanceJob'
import { fixHref, positiveInteger, readinessHref } from './readiness'
import { ALL_OF, RUN_KEY, RUNS_KEY, SHOW_KEY } from './keys'
import { CheckActionsProvider, type CheckActions } from './ReadinessFix'
import { runFailure } from './runs'
import { useRuns, useShowFollowsRuns } from './useRuns'
import { useRunNow } from './useRunNow'
import { startCheckProblem, useStartForm } from './useStartForm'
import { workflowsApi } from './api'
import { DefinitionTab } from './DefinitionTab'
import { DiagramTab } from './DiagramTab'
import { WorkflowDesigner, type DesignerRequest } from './WorkflowDesigner'
import { workflowState } from './present'
import { ReadinessTab } from './ReadinessTab'
import { MetaLine, metaParts, subtitleOf } from './pageMeta'
import {
  designerFixText,
  type FailedStreak,
  failedRunAsk,
  AGENT_CHANGED_TITLE,
  failedStreak,
  failedStreakTitle,
  JOB_NOT_GRANTED,
  laterRunSince,
  PAUSED_CHECK,
  pausedAfterFailures,
  redCheckKey,
  redCheckTitle,
  redChecks,
  moreChecksTitle,
  noteRow,
  SHOWN_CHECKS,
} from './pageNotes'
import { AgentChangedDetail } from './AgentChangedDetail'
import { useWorkingCopyChanged } from './workingCopy'
import { useVersionTest } from './useVersionTest'
import { useWaiting } from './useWaiting'
import { RunsTab } from './RunsTab'
import { SettingsTab } from './SettingsTab'
import type { Definition, Viewer, WorkflowCheck, WorkflowRunDetail, WorkflowShow } from './types'
import { mayOperate, pausedNote, roleOf, useWorkflowControls } from './useControls'
import {
  byUrgency,
  ConfirmAction,
  type DetailPageProps,
  IconButton,
  Note,
  type NoteAction,
  type NoteItem,
  type OverflowMenuItem,
  SkeletonShape,
  StateView,
  UrlTabs,
  useNarrow,
} from '../../patterns'
import { useBrand } from '../../brand'

const RUN_POLL_MS = 4000

export interface WorkflowPage {
  props: Omit<DetailPageProps<WorkflowShow>, 'children'>
  body: ReactNode
}

export function useWorkflowPage(id: string, underAdmin: boolean): WorkflowPage {
  const brand = useBrand()
  const { api, bootstrap, embedded } = useRouteContext({ from: '__root__' })
  const client = useMemo(() => workflowsApi(api), [api])
  const viewer = useMemo<Viewer>(
    () => ({
      id: bootstrap.user.id,
      email: bootstrap.user.email,
      isAdmin: bootstrap.user.is_admin,
    }),
    [bootstrap.user],
  )
  const router = useRouter()
  const queryClient = useQueryClient()
  const searchStr = useRouterState({ select: (state) => state.location.searchStr })
  const pathname = useRouterState({ select: (state) => state.location.pathname })
  const wantsDesigner = designerRequested(searchStr)
  const askedFor = askedStep(searchStr)
  const params = useMemo(() => new URLSearchParams(searchStr), [searchStr])
  const activateRaw = params.get('activate')
  const readinessVersion = positiveInteger(params.get('version'))
  const [activateProblem, setActivateProblem] = useState<string | null>(null)
  const [designerRequest, setDesignerRequest] = useState<DesignerRequest | null>(null)
  const consumed = useRef<string | null>(null)
  const query = useQuery({
    queryKey: SHOW_KEY(id),
    queryFn: () => client.show(id),
  })
  const show = query.data
  const designable =
    bootstrap.flags?.guards.agent_workflows_authoring !== false && canDesign(show, viewer.isAdmin)
  const openDesigner = useCallback(() => setDesignerRequest({ text: null }), [])
  const takeDesignerRequest = useCallback(() => setDesignerRequest(null), [])
  const role = roleOf(show, viewer.id)
  const runsPage = useRuns(client, id, show?.can_manage === true && !query.isError)
  const waiting = useWaiting(
    api,
    id,
    show !== undefined && !query.isError && show.deputy_view !== true && show.instance !== true,
    runsPage.data?.rows,
  )
  useShowFollowsRuns(id, runsPage.data?.rows)
  const runNow = useRunNow(api, id, show?.instance)
  const versionTest = useVersionTest(client, show)
  const state = workflowState(show ?? {})
  const controls = useWorkflowControls(api, show, state, role)
  const streak = failedStreak(
    runsPage.data?.rows,
    show ? (show.active_activation_id ?? null) : undefined,
  )
  const pausedByRuns = pausedAfterFailures(show?.paused, streak)
  const instance = show?.instance === true
  const editedCopy = useWorkingCopyChanged(id)
  const deputyView = show?.deputy_view === true
  const runs = runsPage.data?.rows
  const onTab = params.get('tab')
  const runParam = params.get('run') || null
  const allRuns = params.get('all') === '1'
  const waitingPick = waiting.settled
    ? waiting.runIds.find((runId) => runs?.some((run) => run.id === runId))
    : undefined
  const onRunsTab = show !== undefined && !deputyView && onTab === 'runs' && !allRuns
  const shownRunId = onRunsTab ? (runParam ?? runToShow(id, runs, waitingPick) ?? null) : null
  const shownRun = useQuery({
    queryKey: RUN_KEY(id, shownRunId ?? ''),
    queryFn: () => client.run(shownRunId as string),
    enabled: shownRunId !== null,
    retry: false,
    refetchInterval: (current) => {
      const data = current.state.data as WorkflowRunDetail | undefined
      return data && !data.reduced && isOpen(data.run) ? RUN_POLL_MS : false
    },
  })
  const shownDetail =
    shownRunId !== null &&
    shownRun.data &&
    !shownRun.data.reduced &&
    shownRun.data.run.artifact_id === id
      ? shownRun.data
      : undefined
  const loadedRunId = shownDetail?.run.id
  useEffect(() => {
    if (loadedRunId) rememberRun(id, loadedRunId)
  }, [id, loadedRunId])
  const failedRunId = shownRunId !== null && shownRun.isError ? shownRunId : null
  useEffect(() => {
    if (failedRunId) forgetRun(id, failedRunId)
  }, [id, failedRunId])
  const goSearch = useCallback(
    (update: (next: URLSearchParams) => void, replace = false) => {
      const { pathname: path, searchStr: current } = router.state.location
      const next = new URLSearchParams(current)
      update(next)
      const text = next.toString()
      void router.navigate({ href: text ? `${path}?${text}` : path, replace, resetScroll: false })
    },
    [router],
  )
  const missingRunId =
    failedRunId !== null &&
    failedRunId === runParam &&
    shownRun.error instanceof ApiError &&
    [400, 404, 422].includes(shownRun.error.status)
      ? failedRunId
      : null
  const otherRuns = runs?.filter((run) => run.id !== missingRunId)
  const fallbackRunId =
    missingRunId !== null ? (openRun(otherRuns)?.id ?? newestRun(otherRuns)?.id ?? null) : null
  const fallbackIsOpen = missingRunId !== null && openRun(otherRuns) !== undefined
  const fallbackName = otherRuns?.find((run) => run.id === fallbackRunId)
  const fallbackMode = fallbackName?.mode === 'test' ? 'test' : 'live'
  const fallbackLabel = fallbackName ? runName(fallbackName, new Date(), otherRuns) : null
  useEffect(() => {
    if (missingRunId === null || fallbackRunId === null) return
    toast.info(
      `That run no longer exists. Showing ${fallbackLabel ?? 'another run'} instead, ${fallbackIsOpen ? 'the run that is still open' : `the newest ${fallbackMode} run`}.`,
    )
    goSearch((next) => next.set('run', fallbackRunId), true)
  }, [missingRunId, fallbackRunId, fallbackIsOpen, fallbackLabel, fallbackMode, goSearch])
  const pickedRunId = onRunsTab && runParam === null ? shownRunId : null
  useEffect(() => {
    if (pickedRunId) goSearch((next) => next.set('run', pickedRunId), true)
  }, [pickedRunId, goSearch])
  const arrival = useRef(searchStr)
  const [arrived, setArrived] = useState(false)
  const landedBare = useMemo(() => {
    const landed = new URLSearchParams(arrival.current)
    return landed.get('tab') === null && !landed.get('run')
  }, [])
  const landingRun = waitingPick ?? openRun(runsPage.data?.rows)?.id
  const landing =
    show !== undefined &&
    !deputyView &&
    landedBare &&
    (!arrived || (landingRun !== undefined && onTab === null))
  const runsSettled = runsPage.isSuccess || runsPage.isError || show?.can_manage !== true
  const deputyRunElsewhere = deputyView && runParam !== null && params.get('tab') !== 'runs'
  useEffect(() => {
    if (deputyRunElsewhere) goSearch((next) => next.set('tab', 'runs'), true)
  }, [deputyRunElsewhere, goSearch])
  const deputyOnly = show?.viewer_is_deputy === true && show?.can_manage !== true
  const stoppable = shownDetail !== undefined && canCancel(shownDetail.run) && !deputyOnly
  const runStateUnknown = shownRunId !== null && shownRun.isPending
  const now = useNow()
  const replayable =
    shownDetail !== undefined &&
    shownDetail.run.id === shownRunId &&
    mayOperate(show, role, 'test_run') &&
    show?.active_version != null &&
    show?.active_activation_id != null &&
    shownDetail.run.parent_run_id == null
  const [stopping, setStopping] = useState(false)
  const [stopProblem, setStopProblem] = useState<string | undefined>()
  const stop = useMutation({
    mutationFn: (runId: string) => client.cancelRun(runId),
    onSuccess: async (result) => {
      setStopping(false)
      setStopProblem(undefined)
      toast.success(result.already_finished ? 'That run had already finished' : 'Stopping the run')
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: RUNS_KEY(id) }),
        queryClient.invalidateQueries({ queryKey: ALL_OF(id) }),
      ])
    },
    onError: (error: unknown) => setStopProblem(workflowError(error)),
  })
  const replay = useMutation({
    mutationFn: (runId: string) => client.startReplay(id, runId, show?.active_activation_id),
    onSuccess: async (run) => {
      toast.success('Replay started as a test run')
      await queryClient.invalidateQueries({ queryKey: RUNS_KEY(id) })
      void router.navigate({ href: workflowRunHref(id, run.id, show?.instance) })
    },
    onError: (error: unknown) => toast.error(workflowError(error)),
  })
  const fixFailedRun = useCallback(
    async (failed: FailedStreak) => {
      await router.navigate({ href: workflowRunHref(id, failed.runId, instance) })
      const detail = await queryClient
        .fetchQuery({
          queryKey: RUN_KEY(id, failed.runId),
          queryFn: () => client.run(failed.runId),
          retry: false,
        })
        .catch(() => null)
      setDesignerRequest({
        text: failedRunAsk(failed, detail ? runFailure(detail) : null),
        send: true,
      })
    },
    [router, id, instance, queryClient, client],
  )
  const designerFix: NoteAction | null =
    designable && streak
      ? { label: 'Fix with the designer', onClick: () => void fixFailedRun(streak) }
      : null
  const resume: NoteAction | null = controls.canResume
    ? { label: 'Resume', onClick: controls.resume }
    : null
  const fixActions =
    (send: boolean): CheckActions =>
    (check) => {
      if (check.code === PAUSED_CHECK)
        return [...(pausedByRuns && designerFix ? [designerFix] : []), ...(resume ? [resume] : [])]
      if (check.fix_in_definition && designable)
        return [
          {
            label: 'Fix this',
            onClick: () => setDesignerRequest({ text: designerFixText(check), send }),
          },
        ]
      return null
    }
  const checkActions = fixActions(false)
  const checkFix = (check: WorkflowCheck): NoteAction[] => {
    const given = checkActions(check)
    if (given) return [...given]
    const href = fixHref(check.fix_link, pathname)
    return href ? [{ label: 'Fix this', href }] : []
  }
  const runNowAvailable =
    !query.isError &&
    mayOperate(show, role, 'start_run') &&
    show?.active_version != null &&
    state.kind === 'active' &&
    show?.needs_reactivation !== true &&
    (show?.agent_changes?.length ?? 0) === 0
  const startForm = useStartForm(client, show, runNowAvailable)
  const startsFromForm = startForm.form !== undefined
  const startProblem = startCheckProblem(startForm)
  const schedule = runsPage.data?.schedule
  const runNowButton = startForm.checking ? (
    <SkeletonShape size="button" />
  ) : startsFromForm ? (
    <IconButton
      variant={controls.canActivate ? 'secondary' : 'primary'}
      label="Fill in the form"
      tooltip="This workflow starts from a form. Fill it in to start a run with your rights."
      onClick={() => void router.navigate({ href: `/workflows/${encodeURIComponent(id)}/form` })}
    >
      Start…
    </IconButton>
  ) : (
    <IconButton
      variant={controls.canActivate ? 'secondary' : 'primary'}
      label="Run now"
      tooltip={
        show?.instance
          ? `Starts the workflow now. It runs as ${brand.full} and starts only its granted job.`
          : 'Starts the workflow now with your rights.'
      }
      disabled={runNow.busy || startForm.checking || startProblem !== null}
      disabledReason={
        startProblem ?? (startForm.checking ? 'Checking how this workflow starts…' : undefined)
      }
      onClick={runNow.start}
    >
      {runNow.busy ? 'Starting…' : 'Run now'}
    </IconButton>
  )
  const tabParam = params.get('tab')
  const editingSettings = tabParam === 'settings' && params.get('from') === 'settings'
  const readinessTabRedirect = tabParam === 'readiness' && show?.deputy_view === false
  useEffect(() => {
    if (!readinessTabRedirect) return
    const { pathname, searchStr: current } = router.state.location
    const rest = new URLSearchParams(current)
    rest.set('tab', 'definition')
    void router.navigate({ href: `${pathname}?${rest.toString()}`, replace: true })
  }, [readinessTabRedirect, router])
  const shownWaitingRun =
    shownRunId !== null && waiting.runIds.includes(shownRunId) ? shownRunId : null
  const lineRunIds =
    shownWaitingRun === null
      ? waiting.runIds
      : waiting.runIds.filter((runId) => runId !== shownWaitingRun)
  const lineCount =
    shownWaitingRun === null
      ? waiting.count
      : waiting.count - (waiting.perRun[shownWaitingRun] ?? 0)
  const waitingLine =
    lineCount > 0 && !deputyView && shownWaitingRun === null ? (
      <WaitingLine
        count={lineCount}
        runs={runs}
        runIds={lineRunIds}
        href={
          show?.can_manage && (waitingPick ?? lineRunIds[0])
            ? workflowRunHref(id, (waitingPick ?? lineRunIds[0]) as string, show.instance)
            : '/inbox'
        }
      />
    ) : null
  const approvalsTab = tabParam === 'approvals' && show !== undefined && !deputyView
  const firstWaiting = runToShow(id, runs, waitingPick)
  const opensRuns = show?.can_manage === true
  useEffect(() => {
    if (!approvalsTab || !waiting.settled) return
    goSearch((next) => {
      if (!opensRuns) {
        next.set('tab', 'diagram')
        next.delete('run')
        return
      }
      next.set('tab', 'runs')
      if (firstWaiting) next.set('run', firstWaiting)
    }, true)
  }, [approvalsTab, waiting.settled, firstWaiting, opensRuns, goSearch])
  useEffect(() => {
    if (arrived || !show) return
    const finish = () => setArrived(true)
    if (searchStr !== arrival.current || show.deputy_view === true) return finish()
    const landed = new URLSearchParams(arrival.current)
    const tab = landed.get('tab')
    if (landed.get('run')) {
      if (tab === null || tab === 'diagram') goSearch((next) => next.set('tab', 'runs'), true)
      return finish()
    }
    if (tab !== null) return finish()
    if (!runsSettled || !waiting.settled) return
    const pick = waitingPick ?? openRun(runsPage.data?.rows)?.id
    if (pick)
      goSearch((next) => {
        next.set('tab', 'runs')
        next.set('run', pick)
      }, true)
    finish()
  }, [
    arrived,
    show,
    searchStr,
    runsSettled,
    runsPage.data?.rows,
    waiting.settled,
    waitingPick,
    goSearch,
  ])

  useEffect(() => {
    if (show)
      document.title = `${show.title ?? 'Workflow'} — ${
        show.instance ? 'Service workflows' : 'Workflows'
      } — ${bootstrap.instance.name}`
  }, [show, bootstrap.instance.name])

  const belongsUnderAdmin = show ? show.instance === true && viewer.isAdmin : underAdmin
  useEffect(() => {
    if (!show || embedded || belongsUnderAdmin === underAdmin) return
    const { searchStr: current, hash } = router.state.location
    void router.navigate({
      href: `${workflowPage(id, belongsUnderAdmin)}${current}${hash ? `#${hash}` : ''}`,
      replace: true,
    })
  }, [show, embedded, belongsUnderAdmin, underAdmin, id, router])

  useEffect(() => {
    const first = takeFirstAsk(id)
    if (first) setDesignerRequest({ text: first, send: true })
  }, [id])
  useEffect(() => {
    if (!wantsDesigner || !show || activateRaw !== null) return
    const { pathname, searchStr: current } = router.state.location
    void router.navigate({ href: withoutDesigner(pathname, current, designable), replace: true })
    if (designable) setDesignerRequest({ text: askedFor ? askAbout(show, askedFor) : null })
  }, [wantsDesigner, show, activateRaw, askedFor, designable, router])

  const showFetching = query.isFetching
  const { activate: openActivation, versionBlockedReason } = controls
  useEffect(() => {
    if (activateRaw === null) {
      consumed.current = null
      return
    }
    if (!show || showFetching) return
    const key = `${id}:${activateRaw}`
    if (consumed.current === key) return
    consumed.current = key
    const { pathname, searchStr: current } = router.state.location
    const rest = new URLSearchParams(current)
    rest.delete('activate')
    const tail = rest.toString()
    void router.navigate({ href: tail ? `${pathname}?${tail}` : pathname, replace: true })
    const wanted = positiveInteger(activateRaw)
    const numbers = show.versions.map((entry) => entry.version_number)
    const newest = numbers[0] ?? null
    const oldest = numbers[numbers.length - 1] ?? null
    if (wanted === null) {
      setActivateProblem('The link names no valid version, so nothing was opened.')
    } else if (!mayOperate(show, role, 'activate')) {
      setActivateProblem(
        show.instance
          ? 'Only an admin can activate a version of this service workflow.'
          : 'Only the owner can activate a version of this workflow.',
      )
    } else if (
      newest === null ||
      wanted > newest ||
      (oldest !== null && wanted >= oldest && !numbers.includes(wanted))
    ) {
      setActivateProblem(`Version ${wanted} does not exist, so nothing was opened.`)
    } else {
      const blocked = versionBlockedReason(wanted)
      if (blocked) setActivateProblem(`Version ${wanted} cannot be activated: ${blocked}.`)
      else {
        setActivateProblem(null)
        openActivation(wanted)
      }
    }
  }, [activateRaw, show, showFetching, id, role, router, openActivation, versionBlockedReason])

  const latestVersion =
    show?.versions.reduce<number | null>(
      (newest, v) => (newest === null || v.version_number > newest ? v.version_number : newest),
      null,
    ) ?? null
  const testable =
    show !== undefined &&
    !deputyView &&
    show.active_version == null &&
    show.can_test_versions &&
    latestVersion !== null
  const testRefusal = show?.versions.find((v) => v.version_number === latestVersion)?.test_refusal
  const testFromForm = show?.version?.version_number === latestVersion && show?.version?.form_fields
  const testLabel = testFromForm ? 'Start test run' : `Test version ${latestVersion}`
  const testItems: OverflowMenuItem[] =
    testable && latestVersion !== null
      ? [
          {
            label: testLabel,
            disabled: versionTest.isPending || Boolean(testRefusal),
            disabledReason: testRefusal ?? 'A test run is starting.',
            onSelect: () => versionTest.mutate(latestVersion),
          },
          ...(shownDetail
            ? [
                {
                  label: 'Replay as test run',
                  disabled: true,
                  onSelect: () => undefined,
                  disabledReason: `Replay runs the active version over a run's input, and no version is active yet. Use ${testLabel} instead.`,
                },
              ]
            : []),
        ]
      : []

  const headerLines = (workflow: WorkflowShow) => {
    const title = workflow.title?.trim() || 'Untitled workflow'
    const { line, full } = subtitleOf(
      workflow.version?.definition as Definition | null | undefined,
      title,
    )
    const parts = metaParts({ show: workflow, viewer, state, schedule })
    const lineNode = line ? <span title={full}>{line}</span> : null
    if (parts.length === 0) return lineNode ?? undefined
    return (
      <>
        {lineNode}
        {line && <br />}
        <MetaLine parts={parts} />
      </>
    )
  }

  const designTab = (backdrop?: ReactNode) =>
    show ? (
      <>
        {waitingLine}
        <DiagramTab
          show={show}
          api={api}
          viewerId={bootstrap.user.id ?? undefined}
          canEdit={show.can_manage && (show.instance !== true || viewer.isAdmin)}
          designable={designable}
          onActivate={mayOperate(show, role, 'activate') ? controls.activate : undefined}
          blockedReason={controls.versionBlockedReason}
          canStartRuns={mayOperate(show, role, 'test_run')}
          backdrop={backdrop}
        />
      </>
    ) : null
  const designContent = designTab()

  const settingsContent = show ? (
    <SettingsTab
      api={api}
      show={show}
      role={role}
      viewer={viewer}
      canEdit={show.can_manage && (show.instance !== true || viewer.isAdmin)}
    />
  ) : null

  const runKnownLater =
    show !== undefined &&
    !deputyView &&
    !query.isError &&
    show.can_manage === true &&
    (landing ||
      (approvalsTab && !waiting.settled) ||
      (onRunsTab && shownRunId === null && !(runsSettled && waiting.settled)))
  const stopButton = (props: { disabledReason?: string }) => (
    <IconButton
      variant="secondary"
      label="Stop run"
      tooltip="Stops the run shown on this page. Steps that have not started will not start."
      disabled={stop.isPending || props.disabledReason !== undefined}
      disabledReason={props.disabledReason}
      onClick={() => {
        setStopProblem(undefined)
        setStopping(true)
      }}
    >
      Stop run
    </IconButton>
  )
  const stopState: { disabledReason?: string } | null =
    deputyOnly || show === undefined || query.isError
      ? null
      : runStateUnknown || runKnownLater
        ? { disabledReason: 'Loading the run' }
        : shownRunId === null
          ? null
          : stoppable
            ? {}
            : {
                disabledReason: shownDetail
                  ? 'This run has finished'
                  : shownRun.isError
                    ? 'The run could not be loaded'
                    : 'This run cannot be stopped from here',
              }
  const stopSlot: ReactNode = stopState ? stopButton(stopState) : null
  const narrowHeader = useNarrow()
  const startItems: OverflowMenuItem[] =
    narrowHeader && runNowAvailable
      ? [
          startsFromForm
            ? {
                label: 'Start…',
                onSelect: () =>
                  void router.navigate({ href: `/workflows/${encodeURIComponent(id)}/form` }),
              }
            : {
                label: 'Run now',
                disabled: runNow.busy || startForm.checking || startProblem !== null,
                disabledReason:
                  startProblem ??
                  (startForm.checking ? 'Checking how this workflow starts…' : undefined),
                onSelect: runNow.start,
              },
        ]
      : []
  const stopItems: OverflowMenuItem[] =
    narrowHeader && stopState
      ? [
          {
            label: 'Stop run',
            disabled: stop.isPending || stopState.disabledReason !== undefined,
            disabledReason: stopState.disabledReason,
            onSelect: () => {
              setStopProblem(undefined)
              setStopping(true)
            },
          },
        ]
      : []

  return {
    props: {
      query,
      header: (workflow) => ({
        eyebrow: workflow.instance ? SERVICE_WORKFLOW : 'Workflow',
        mark: workflow.instance ? <ServiceIcon size={24} /> : undefined,
        title: workflow.title?.trim() || 'Untitled workflow',
        back: workflow.instance
          ? { href: SERVICE_WORKFLOWS_PAGE, label: 'Service workflows' }
          : { href: '/workflows', label: 'All workflows' },
        status: { label: state.label, tone: state.tone },
        subtitle: headerLines(workflow),
        secondaryAction:
          !narrowHeader && (runNowAvailable || stopSlot !== null) ? (
            <>
              {runNowAvailable ? runNowButton : null}
              {stopSlot}
            </>
          ) : undefined,
        primaryAction: controls.canActivate ? (
          <IconButton
            variant="primary"
            label={controls.activateChecking ? 'Checking readiness…' : controls.activateLabel}
            disabled={controls.activateChecking}
            disabledReason={controls.activateBlockedReason}
            onClick={() => controls.activate()}
          >
            {controls.activateLabel}
          </IconButton>
        ) : undefined,
        menu: [
          ...startItems,
          ...stopItems,
          ...(replayable
            ? [
                {
                  label: 'Replay as test run',
                  disabled: replay.isPending,
                  onSelect: () => shownDetail && replay.mutate(shownDetail.run.id),
                },
              ]
            : []),
          ...testItems,
          ...(designable ? [{ label: 'Ask the designer', onSelect: openDesigner }] : []),
          ...(deputyView
            ? []
            : [{ label: 'Version history', href: workflowVersionsHref(id, show?.instance) }]),
          ...(controls.canRecheck
            ? [{ label: 'Check readiness again', onSelect: controls.recheck }]
            : []),
          ...(controls.canPause
            ? [{ label: 'Pause', disabled: controls.busy, onSelect: controls.pause }]
            : []),
          ...(controls.canDeactivate
            ? [{ label: 'Deactivate…', danger: true, onSelect: controls.deactivate }]
            : []),
        ],
      }),
      notes: (workflow) => {
        const text = pausedNote(workflow)
        const grantNote = grantProblem(workflow)
        const allRed = (editedCopy ? [] : redChecks(controls.checks, text !== null)).filter(
          (check) => !(grantNote && check.code === JOB_NOT_GRANTED),
        )
        const openRun: NoteAction | null =
          streak && streak.runId !== shownRunId
            ? { label: 'Open the run', href: workflowRunHref(id, streak.runId, workflow.instance) }
            : null
        const failureActions = [designerFix, openRun].filter(
          (action): action is NoteAction => action !== null,
        )
        const shownChecks =
          allRed.length > SHOWN_CHECKS + 1 ? allRed.slice(0, SHOWN_CHECKS) : allRed
        const hiddenChecks = allRed.length - shownChecks.length
        const items: NoteItem[] = [
          ...(text
            ? [
                pausedByRuns
                  ? noteRow({
                      id: 'paused',
                      tone: 'danger',
                      title: pausedByRuns,
                      detail: 'Fix the cause, then resume it.',
                      actions: [...failureActions, ...(resume ? [resume] : [])],
                    })
                  : noteRow({
                      id: 'paused',
                      tone: 'warn',
                      title: 'This workflow is paused',
                      detail: text,
                      actions: resume ? [resume] : [],
                    }),
              ]
            : []),
          ...(activateProblem
            ? [
                {
                  id: 'activation-not-opened',
                  tone: 'warn' as const,
                  title: 'The activation was not opened',
                  detail: activateProblem,
                  onDismiss: () => setActivateProblem(null),
                },
              ]
            : []),
          ...(grantNote
            ? [
                {
                  id: 'job-grant',
                  tone: 'warn' as const,
                  title: workflow.job_grant
                    ? 'It may start a different job'
                    : 'It may start no job yet',
                  detail: grantNote,
                  action: mayOperate(workflow, role, 'grant_job')
                    ? {
                        label: workflow.job_grant ? 'Change job' : 'Grant job',
                        href: `${workflowPage(id, workflow.instance)}?tab=settings&grant=change#workflow-job-grant`,
                      }
                    : undefined,
                },
              ]
            : []),
          ...((workflow.agent_changes?.length ?? 0) > 0 && !text
            ? [
                {
                  id: 'agent-changed',
                  tone: 'warn' as const,
                  title: AGENT_CHANGED_TITLE,
                  detail: (
                    <AgentChangedDetail
                      id={id}
                      instance={workflow.instance}
                      version={workflow.active_version ?? null}
                      changes={workflow.agent_changes ?? []}
                    />
                  ),
                  action:
                    controls.canActivate &&
                    mayOperate(workflow, role, 'activate') &&
                    workflow.active_version != null
                      ? {
                          label: `Activate version ${workflow.active_version} again`,
                          onClick: () => controls.activate(workflow.active_version ?? undefined),
                        }
                      : undefined,
                },
              ]
            : []),
          ...(workflow.needs_reactivation && !text
            ? [
                {
                  id: 'authority-changed',
                  tone: 'warn' as const,
                  title: 'Its authority changed',
                  detail:
                    'A consent, a deputy or the owner changed since this version was activated. The owner activates it again before it runs.',
                },
              ]
            : []),
        ]
        const extra: NoteItem[] = [
          ...shownChecks.map((check): NoteItem =>
            noteRow({
              id: redCheckKey(check),
              tone: 'warn',
              title: redCheckTitle(check),
              detail: check.fix_text ?? undefined,
              actions: checkFix(check),
            }),
          ),
          ...(hiddenChecks > 0
            ? [
                {
                  id: 'readiness-more',
                  tone: 'warn' as const,
                  title: moreChecksTitle(hiddenChecks),
                  action: {
                    label: 'Show all',
                    href: readinessHref(
                      id,
                      workflow.versions[0]?.version_number ?? null,
                      workflow.instance,
                    ),
                  },
                },
              ]
            : []),
          ...(streak && !pausedByRuns && !laterRunSince(runs, streak)
            ? [
                noteRow({
                  id: 'last-run-failed',
                  tone: 'danger',
                  title: failedStreakTitle(streak),
                  actions: failureActions,
                }),
              ]
            : []),
        ]
        const all = [...items, ...extra]
        return all.length > 0 ? <Note items={byUrgency(all)} /> : null
      },
      sections: () => [],
      loading: 'Loading workflow…',
      failed: (
        <StateView
          state="failed"
          message="Failed to load this workflow."
          action={
            <Button type="button" variant="secondary" onClick={() => void query.refetch()}>
              Try again
            </Button>
          }
        />
      ),
      notFound: (
        <StateView
          state="not_found"
          message="This workflow does not exist or is not shared with you."
        />
      ),
    },
    body: (
      <>
        {show && approvalsTab && (
          <StateView state="loading" message="Opening the run that waits for you…" />
        )}
        {show && !approvalsTab && (
          <CheckActionsProvider value={checkActions}>
            <WorkflowDesigner
              show={show}
              client={client}
              designable={designable}
              request={designerRequest}
              onRequestTaken={takeDesignerRequest}
            >
              {landing ? (
                <StateView state="loading" message="Opening the workflow…" />
              ) : onTab === 'definition' && !deputyView ? (
                <div className="tw:flex tw:flex-col tw:gap-4">
                  <div className="back-row tw:flex tw:items-center">
                    <Button
                      type="button"
                      variant="invisible"
                      size="small"
                      onClick={() =>
                        void router.navigate({
                          href: `${workflowPage(id, show.instance)}?tab=diagram`,
                        })
                      }
                    >
                      <ArrowLeftIcon size={14} aria-hidden />
                      Back to Design
                    </Button>
                  </div>
                  {waitingLine}
                  <DefinitionTab
                    api={api}
                    show={show}
                    onActivate={mayOperate(show, role, 'activate') ? controls.activate : undefined}
                    blockedReason={controls.versionBlockedReason}
                    canEdit={show.can_manage && (show.instance !== true || viewer.isAdmin)}
                    readiness={role !== 'none' || show.can_manage}
                    isOwner={role === 'owner'}
                    initialVersion={readinessVersion}
                  />
                </div>
              ) : (
                <UrlTabs
                  label="Workflow"
                  source={{ param: 'tab' }}
                  defaultTab="diagram"
                  resetParams={deputyView ? ['run', 'version'] : ['run', 'all', 'version', 'step']}
                  tabs={
                    show.deputy_view
                      ? [
                          {
                            id: 'readiness',
                            title: 'Readiness',
                            content: <ReadinessTab api={api} show={show} reduced />,
                          },
                          {
                            id: 'runs',
                            title: 'Runs',
                            content: (
                              <RunsTab api={api} show={show} isOwner={false} canStartRuns={false} />
                            ),
                          },
                        ]
                      : [
                          {
                            id: 'diagram',
                            title: 'Design',
                            content: designContent,
                          },
                          {
                            id: 'runs',
                            title: 'Runs',
                            content: (
                              <>
                                {waitingLine}
                                {shownRunId !== null && shownRun.isError && (
                                  <div>
                                    <Button
                                      type="button"
                                      variant="invisible"
                                      size="small"
                                      onClick={() =>
                                        void router.navigate({
                                          href: workflowRunsHref(id, show.instance),
                                        })
                                      }
                                    >
                                      <ArrowLeftIcon size={14} aria-hidden />
                                      All runs
                                    </Button>
                                  </div>
                                )}
                                {missingRunId !== null ? (
                                  <StateView
                                    state="not_found"
                                    message="That run does not exist any more, or the link to it is wrong."
                                  />
                                ) : shownRunId !== null ? (
                                  <DiagramTab
                                    key={`run:${shownRunId}`}
                                    show={show}
                                    api={api}
                                    viewerId={bootstrap.user.id ?? undefined}
                                    canEdit={
                                      show.can_manage && (show.instance !== true || viewer.isAdmin)
                                    }
                                    designable={designable}
                                    onActivate={
                                      mayOperate(show, role, 'activate')
                                        ? controls.activate
                                        : undefined
                                    }
                                    blockedReason={controls.versionBlockedReason}
                                    canStartRuns={mayOperate(show, role, 'test_run')}
                                    runId={shownRunId}
                                    runPicker={{
                                      runs: runs ?? [],
                                      runHref: (runId) => workflowRunHref(id, runId, show.instance),
                                      allRunsHref: workflowRunsHref(id, show.instance),
                                      waiting: new Set(waiting.runIds),
                                      moreWaiting:
                                        shownWaitingRun !== null &&
                                        lineRunIds.length > 0 &&
                                        !deputyView &&
                                        show.can_manage &&
                                        lineRunIds[0]
                                          ? {
                                              count: lineRunIds.length,
                                              href: workflowRunHref(
                                                id,
                                                lineRunIds[0],
                                                show.instance,
                                              ),
                                            }
                                          : undefined,
                                    }}
                                  />
                                ) : !allRuns && show.can_manage && !runsSettled ? (
                                  <StateView state="loading" message="Loading runs…" />
                                ) : (
                                  <RunsTab
                                    api={api}
                                    show={show}
                                    isOwner={role === 'owner'}
                                    canStartRuns={mayOperate(show, role, 'test_run')}
                                  />
                                )}
                              </>
                            ),
                          },
                          {
                            id: 'settings',
                            title: 'Settings',
                            content: editingSettings ? (
                              designTab(settingsContent)
                            ) : (
                              <>
                                {waitingLine}
                                {settingsContent}
                              </>
                            ),
                          },
                        ]
                  }
                />
              )}
            </WorkflowDesigner>
          </CheckActionsProvider>
        )}
        <CheckActionsProvider value={fixActions(true)}>{controls.dialogs}</CheckActionsProvider>
        <ConfirmAction
          open={stopping}
          title={shownDetail ? stopTitle(shownDetail.run, now, runs) : 'Stop this run?'}
          body={shownDetail ? stopRunBody(shownDetail.run) : ''}
          confirmLabel="Yes, stop the run"
          busyLabel="Stopping…"
          busy={stop.isPending}
          error={stopProblem}
          onCancel={() => {
            setStopping(false)
            setStopProblem(undefined)
          }}
          onConfirm={() => shownDetail && stop.mutate(shownDetail.run.id)}
        />
      </>
    ),
  }
}
