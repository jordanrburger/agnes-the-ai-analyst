import { useQuery } from '@tanstack/react-query'
import { createFileRoute, useRouter, useRouterState } from '@tanstack/react-router'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  askAbout,
  askedStep,
  canDesign,
  designerHref,
  designerRequested,
  takeFirstAsk,
  withoutDesigner,
} from '../../features/workflows/designer'
import { SERVICE_WORKFLOW, ServiceIcon } from '../../features/workflows/ServiceWorkflows'
import { ActivateReason } from '../../features/workflows/ActivateReason'
import { grantProblem } from '../../features/workflows/instanceJob'
import { positiveInteger, readinessHref } from '../../features/workflows/readiness'
import { SHOW_KEY } from '../../features/workflows/keys'
import { scheduleNote } from '../../features/workflows/runs'
import { useRuns } from '../../features/workflows/useRuns'
import { useRunNow } from '../../features/workflows/useRunNow'
import { startCheckProblem, useStartForm } from '../../features/workflows/useStartForm'
import { workflowsApi } from '../../features/workflows/api'
import { ApprovalsTab } from '../../features/workflows/ApprovalsTab'
import { TasksSection } from '../../features/workflows/TasksSection'
import { DefinitionTab } from '../../features/workflows/DefinitionTab'
import { DiagramTab, type DesignerRequest } from '../../features/workflows/DiagramTab'
import { ownerOf } from '../../features/workflows/columns'
import { workflowState } from '../../features/workflows/present'
import { ReadinessTab } from '../../features/workflows/ReadinessTab'
import { RunsTab } from '../../features/workflows/RunsTab'
import { SettingsTab } from '../../features/workflows/SettingsTab'
import type {
  NextSchedule,
  Viewer,
  WorkflowListItem,
  WorkflowShow,
} from '../../features/workflows/types'
import {
  mayOperate,
  pausedNote,
  roleOf,
  useWorkflowControls,
} from '../../features/workflows/useControls'
import {
  DetailPage,
  byUrgency,
  IconButton,
  InfoTip,
  Note,
  type NoteItem,
  StateView,
  Timestamp,
  UrlTabs,
} from '../../patterns'

function scheduleFactOf(schedule: NextSchedule) {
  const note = scheduleNote(schedule)
  return {
    label: 'Next scheduled opportunity',
    value: schedule.next_at ? (
      <>
        <Timestamp value={schedule.next_at} />
        {note ? ` · ${note}` : ''}
      </>
    ) : (
      (note ?? '—')
    ),
  }
}

export const Route = createFileRoute('/workflows/$artifact_id')({
  component: WorkflowRoute,
})

function WorkflowRoute() {
  const { artifact_id: id } = Route.useParams()
  const { api, bootstrap } = Route.useRouteContext()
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
  const searchStr = useRouterState({ select: (state) => state.location.searchStr })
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
  const openDesigner = useCallback(() => {
    const { pathname, searchStr: current } = router.state.location
    void router.navigate({ href: designerHref(pathname, current) })
  }, [router])
  const takeDesignerRequest = useCallback(() => setDesignerRequest(null), [])
  const role = roleOf(show, viewer.id)
  const runsPage = useRuns(client, id, show?.can_manage === true && !query.isError)
  const runNow = useRunNow(api, id)
  const state = workflowState(show ?? {})
  const controls = useWorkflowControls(api, show, state, role)
  const runNowAvailable =
    !query.isError &&
    mayOperate(show, role, 'start_run') &&
    show?.active_version != null &&
    state.kind === 'active' &&
    show?.needs_reactivation !== true
  const startForm = useStartForm(client, show, runNowAvailable)
  const startsFromForm = startForm.form !== undefined
  const startProblem = startCheckProblem(startForm)
  const schedule = runsPage.data?.schedule
  const scheduleFact = schedule ? scheduleFactOf(schedule) : null
  const runNowButton = startsFromForm ? (
    <span className="tw:inline-flex tw:items-center tw:gap-1">
      <IconButton
        variant={controls.canActivate ? 'secondary' : 'primary'}
        label="Fill in the form"
        onClick={() => void router.navigate({ href: `/workflows/${encodeURIComponent(id)}/form` })}
      >
        Start…
      </IconButton>
      <InfoTip label="About Start">
        This workflow starts from a form. Fill it in to start a run with your rights.
      </InfoTip>
    </span>
  ) : (
    <span className="tw:inline-flex tw:items-center tw:gap-1">
      <IconButton
        variant={controls.canActivate ? 'secondary' : 'primary'}
        label="Run now"
        disabled={runNow.busy || startForm.checking || startProblem !== null}
        disabledReason={
          startProblem ?? (startForm.checking ? 'Checking how this workflow starts…' : undefined)
        }
        onClick={runNow.start}
      >
        {runNow.busy ? 'Starting…' : 'Run now'}
      </IconButton>
      <InfoTip label="About Run now">
        {show?.instance
          ? 'Starts the workflow now. It runs as Agnes and starts only its granted job.'
          : 'Starts the workflow now with your rights.'}
      </InfoTip>
    </span>
  )

  useEffect(() => {
    if (show)
      document.title = `${show.title ?? 'Workflow'} — Workflows — ${bootstrap.instance.name}`
  }, [show, bootstrap.instance.name])

  const latest = show?.versions[0]?.version_number ?? null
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

  return (
    <DetailPage<WorkflowShow>
      query={query}
      header={(workflow) => ({
        eyebrow: workflow.instance ? SERVICE_WORKFLOW : 'Workflow',
        mark: workflow.instance ? <ServiceIcon size={24} /> : undefined,
        title: workflow.title?.trim() || 'Untitled workflow',
        back: { href: '/workflows', label: 'All workflows' },
        status: { label: state.label, tone: state.tone },
        facts: [
          ...(scheduleFact ? [scheduleFact] : []),
          {
            label: 'Owner',
            value: ownerOf(
              {
                owner_user_id: workflow.owner_user_id,
                owner_name: workflow.owner_name,
                owner_email: workflow.owner_email,
              } as WorkflowListItem,
              viewer,
            ),
          },
          {
            label: 'Version',
            value: workflow.active_version
              ? `Version ${workflow.active_version} is active`
              : latest
                ? `Version ${latest}, not active`
                : 'None saved',
          },
        ],
        secondaryAction: runNowAvailable && controls.canActivate ? runNowButton : undefined,
        primaryAction: controls.canActivate ? (
          <span className="tw:inline-flex tw:flex-wrap tw:items-center tw:gap-3">
            <IconButton
              variant="primary"
              label={controls.activateChecking ? 'Checking readiness…' : controls.activateLabel}
              disabled={controls.activateChecking}
              disabledReason={controls.activateBlockedReason}
              onClick={() => controls.activate()}
            >
              {controls.activateLabel}
            </IconButton>
            <ActivateReason
              checking={controls.activateChecking}
              failed={controls.readinessFailed}
              reason={controls.activateBlockedReason}
              href={readinessHref(id, latest)}
              onRecheck={controls.recheck}
            />
          </span>
        ) : runNowAvailable ? (
          runNowButton
        ) : undefined,
        menu: [
          ...(designable ? [{ label: 'Ask the designer', onSelect: openDesigner }] : []),
          ...(controls.canPause
            ? [{ label: 'Pause', disabled: controls.busy, onSelect: controls.pause }]
            : []),
          ...(controls.canDeactivate
            ? [{ label: 'Deactivate…', danger: true, onSelect: controls.deactivate }]
            : []),
        ],
      })}
      notes={(workflow) => {
        const text = pausedNote(workflow)
        const items: NoteItem[] = [
          ...(text
            ? [
                {
                  id: 'paused',
                  tone: 'warn' as const,
                  title: 'This workflow is paused',
                  detail: text,
                  action: controls.canResume
                    ? { label: 'Resume', onClick: controls.resume }
                    : undefined,
                },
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
                        href: `/workflows/${encodeURIComponent(id)}?tab=settings`,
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
        return items.length > 0 ? <Note items={byUrgency(items)} /> : null
      }}
      sections={() => []}
      loading="Loading workflow…"
      failed={<StateView state="failed" message="Failed to load this workflow." />}
      notFound={
        <StateView
          state="not_found"
          message="This workflow does not exist or is not shared with you."
        />
      }
    >
      {show && (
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
                    content: <RunsTab api={api} show={show} isOwner={false} canStartRuns={false} />,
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
                        canEdit={show.can_manage && (show.instance !== true || viewer.isAdmin)}
                        designable={designable}
                        designerRequest={designerRequest}
                        onDesignerRequestTaken={takeDesignerRequest}
                        onActivate={
                          mayOperate(show, role, 'activate') ? controls.activate : undefined
                        }
                        blockedReason={controls.versionBlockedReason}
                      />
                    ),
                  },
                  {
                    id: 'readiness',
                    title: 'Readiness',
                    content: (
                      <ReadinessTab
                        api={api}
                        show={show}
                        versionOverride={readinessVersion}
                        isOwner={role === 'owner'}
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
                  ...(show.instance
                    ? []
                    : [
                        {
                          id: 'approvals',
                          title: 'Waiting for you',
                          content: (
                            <div className="tw:flex tw:flex-col tw:gap-4">
                              <TasksSection api={api} show={show} />
                              <ApprovalsTab api={api} show={show} />
                            </div>
                          ),
                        },
                      ]),
                  {
                    id: 'definition',
                    title: 'Definition',
                    content: (
                      <DefinitionTab
                        api={api}
                        show={show}
                        onActivate={
                          mayOperate(show, role, 'activate') ? controls.activate : undefined
                        }
                        blockedReason={controls.versionBlockedReason}
                        canEdit={show.can_manage && (show.instance !== true || viewer.isAdmin)}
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
                        state={state}
                        role={role}
                        viewer={viewer}
                      />
                    ),
                  },
                ]
          }
        />
      )}
      {controls.dialogs}
    </DetailPage>
  )
}
