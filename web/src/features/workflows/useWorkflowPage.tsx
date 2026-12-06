import { Button } from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useRouteContext, useRouter, useRouterState } from '@tanstack/react-router'
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import {
  askAbout,
  askedStep,
  canDesign,
  designerRequested,
  takeFirstAsk,
  withoutDesigner,
} from './designer'
import { SERVICE_WORKFLOW, ServiceIcon } from './ServiceWorkflows'
import { SERVICE_WORKFLOWS_PAGE, workflowPage, workflowRunHref } from './paths'
import { grantProblem } from './instanceJob'
import { fixHref, positiveInteger, readinessHref } from './readiness'
import { RUN_KEY, SHOW_KEY } from './keys'
import { CheckActionsProvider, type CheckActions } from './ReadinessFix'
import { runFailure } from './runs'
import { useRuns, useShowFollowsRuns } from './useRuns'
import { useRunNow } from './useRunNow'
import { startCheckProblem, useStartForm } from './useStartForm'
import { workflowsApi } from './api'
import { ApprovalsTab } from './ApprovalsTab'
import { TasksSection } from './TasksSection'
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
  PAUSED_CHECK,
  pausedAfterFailures,
  redCheckKey,
  redCheckTitle,
  redChecks,
  moreChecksTitle,
  noteRow,
  SHOWN_CHECKS,
  waitingTitle,
} from './pageNotes'
import { AgentChangedDetail } from './AgentChangedDetail'
import { useWorkingCopyChanged } from './workingCopy'
import { useWaiting } from './useWaiting'
import { RunsTab } from './RunsTab'
import { SettingsTab } from './SettingsTab'
import type { Definition, Viewer, WorkflowCheck, WorkflowShow } from './types'
import { mayOperate, pausedNote, roleOf, useWorkflowControls } from './useControls'
import {
  byUrgency,
  type DetailPageProps,
  IconButton,
  Note,
  type NoteAction,
  type NoteItem,
  StateView,
  Timestamp,
  UrlTabs,
} from '../../patterns'
import { useBrand } from '../../brand'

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
  useShowFollowsRuns(id, runsPage.data?.rows)
  const runNow = useRunNow(api, id, show?.instance)
  const state = workflowState(show ?? {})
  const controls = useWorkflowControls(api, show, state, role)
  const streak = failedStreak(
    runsPage.data?.rows,
    show ? (show.active_activation_id ?? null) : undefined,
  )
  const pausedByRuns = pausedAfterFailures(show?.paused, streak)
  const instance = show?.instance === true
  const editedCopy = useWorkingCopyChanged(id)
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
  const runNowButton = startsFromForm ? (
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
  const waiting = useWaiting(
    api,
    id,
    show !== undefined && !query.isError && show.deputy_view !== true && show.instance !== true,
    runsPage.data?.rows,
  )
  const tabParam = params.get('tab')
  const shownRun = params.get('run')
  const onDiagram = tabParam === null || tabParam === 'diagram'
  const shownRunRow = shownRun ? runsPage.data?.rows.find((row) => row.id === shownRun) : undefined
  const leaveRun = useCallback(() => {
    const { pathname, searchStr: current } = router.state.location
    const rest = new URLSearchParams(current)
    rest.delete('run')
    const tail = rest.toString()
    void router.navigate({ href: tail ? `${pathname}?${tail}` : pathname, replace: true })
  }, [router])
  const readinessTabRedirect = tabParam === 'readiness' && show?.deputy_view === false
  useEffect(() => {
    if (!readinessTabRedirect) return
    const { pathname, searchStr: current } = router.state.location
    const rest = new URLSearchParams(current)
    rest.set('tab', 'definition')
    void router.navigate({ href: `${pathname}?${rest.toString()}`, replace: true })
  }, [readinessTabRedirect, router])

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
        secondaryAction: runNowAvailable && controls.canActivate ? runNowButton : undefined,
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
        ) : runNowAvailable ? (
          runNowButton
        ) : undefined,
        menu: [
          ...(designable ? [{ label: 'Ask the designer', onSelect: openDesigner }] : []),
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
        const allRed = editedCopy ? [] : redChecks(controls.checks, text !== null)
        const openRun: NoteAction | null = streak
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
          ...(grantProblem(workflow)
            ? [
                {
                  id: 'job-grant',
                  tone: 'warn' as const,
                  title: workflow.job_grant
                    ? 'It may start a different job'
                    : 'It may start no job yet',
                  detail: grantProblem(workflow),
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
          ...(streak && !pausedByRuns
            ? [
                noteRow({
                  id: 'last-run-failed',
                  tone: 'danger',
                  title: failedStreakTitle(streak),
                  actions: failureActions,
                }),
              ]
            : []),
          ...(waiting > 0
            ? [
                {
                  id: 'waiting-for-you',
                  tone: 'warn' as const,
                  title: waitingTitle(waiting),
                  action: {
                    label: 'Open',
                    href: `${workflowPage(id, workflow.instance)}?tab=approvals`,
                  },
                },
              ]
            : []),
          ...(shownRun && onDiagram && !workflow.deputy_view
            ? [
                {
                  id: 'run-shown',
                  tone: 'neutral' as const,
                  title: (
                    <>
                      {'Showing the run of '}
                      <Timestamp
                        value={
                          shownRunRow ? (shownRunRow.started_at ?? shownRunRow.created_at) : null
                        }
                        empty="an earlier time"
                      />
                    </>
                  ),
                  action: {
                    label: 'Read the run as text',
                    href: workflowRunHref(id, shownRun, workflow.instance),
                  },
                  secondary: { label: 'Back to the diagram', onClick: leaveRun },
                },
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
        {show && (
          <CheckActionsProvider value={checkActions}>
            <WorkflowDesigner
              show={show}
              client={client}
              designable={designable}
              request={designerRequest}
              onRequestTaken={takeDesignerRequest}
            >
              <UrlTabs
                label="Workflow"
                source={{ param: 'tab' }}
                defaultTab="diagram"
                resetParams={['run', 'version']}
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
                          title: 'Diagram',
                          content: (
                            <DiagramTab
                              show={show}
                              api={api}
                              viewerId={bootstrap.user.id ?? undefined}
                              canEdit={
                                show.can_manage && (show.instance !== true || viewer.isAdmin)
                              }
                              designable={designable}
                              onActivate={
                                mayOperate(show, role, 'activate') ? controls.activate : undefined
                              }
                              blockedReason={controls.versionBlockedReason}
                            />
                          ),
                        },
                        {
                          id: 'runs',
                          title: 'Runs',
                          content: (
                            <RunsTab
                              api={api}
                              show={show}
                              isOwner={role === 'owner'}
                              canStartRuns={mayOperate(show, role, 'test_run')}
                            />
                          ),
                        },
                        ...(!show.instance && (waiting > 0 || tabParam === 'approvals')
                          ? [
                              {
                                id: 'approvals',
                                title:
                                  waiting > 0 ? `Waiting for you (${waiting})` : 'Waiting for you',
                                content: (
                                  <div className="tw:flex tw:flex-col tw:gap-4">
                                    <TasksSection api={api} show={show} />
                                    <ApprovalsTab api={api} show={show} />
                                  </div>
                                ),
                              },
                            ]
                          : []),
                        {
                          id: 'definition',
                          title: 'Versions',
                          content: (
                            <DefinitionTab
                              api={api}
                              show={show}
                              onActivate={
                                mayOperate(show, role, 'activate') ? controls.activate : undefined
                              }
                              blockedReason={controls.versionBlockedReason}
                              canEdit={
                                show.can_manage && (show.instance !== true || viewer.isAdmin)
                              }
                              readiness={role !== 'none' || show.can_manage}
                              isOwner={role === 'owner'}
                              initialVersion={readinessVersion}
                            />
                          ),
                        },
                        {
                          id: 'settings',
                          title: 'Settings',
                          content: (
                            <SettingsTab
                              api={api}
                              show={show}
                              role={role}
                              viewer={viewer}
                              canEdit={
                                show.can_manage && (show.instance !== true || viewer.isAdmin)
                              }
                            />
                          ),
                        },
                      ]
                }
              />
            </WorkflowDesigner>
          </CheckActionsProvider>
        )}
        <CheckActionsProvider value={fixActions(true)}>{controls.dialogs}</CheckActionsProvider>
      </>
    ),
  }
}
