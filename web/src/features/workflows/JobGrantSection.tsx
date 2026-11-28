import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useRouter, useRouterState } from '@tanstack/react-router'
import { useCallback, useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { AppLink, ConfirmAction, FactList, Note, Timestamp, type Fact } from '../../patterns'
import { DialogShell } from '../../patterns/DialogShell'
import { useFormSections, type FormValues } from '../../patterns/FormPage'
import { SectionCard } from '../../patterns/SectionCard'
import { toast } from '../../patterns/toast'
import { workflowsApi, type WorkflowsApi } from './api'
import { workflowError } from './errors'
import { grantImpact, suggestedJob } from './instanceJob'
import { ACTIVATION_VERSION_KEY, ALL_OF, SHOW_KEY } from './keys'
import { personLabel } from './present'
import { useServiceJobs } from './ServiceJobPicker'
import type { Viewer, WorkflowJobGrant, WorkflowShow } from './types'

export const GRANT_PARAM_VALUE = 'change'

function text(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

function workflowName(show: WorkflowShow): string {
  return show.title?.trim() || 'This workflow'
}

function useActiveDefinition(client: WorkflowsApi, show: WorkflowShow): unknown {
  const active = show.active_version ?? null
  const shown = active !== null && show.version?.version_number === active
  const fetched = useQuery({
    queryKey: ACTIVATION_VERSION_KEY(show.artifact_id, active),
    queryFn: () => client.show(show.artifact_id, active),
    enabled: active !== null && !shown,
  })
  return shown ? show.version?.definition : fetched.data?.version?.definition
}

function GrantDialog({
  client,
  show,
  onClose,
}: {
  client: WorkflowsApi
  show: WorkflowShow
  onClose: () => void
}) {
  const forms = useFormSections()
  const queryClient = useQueryClient()
  const suggested = suggestedJob(show)
  const picker = useServiceJobs(client, suggested?.app ?? '')
  const initial: FormValues = { app: suggested?.app ?? '', job: suggested?.job ?? '' }
  const [values, setValues] = useState<FormValues>(initial)
  const [failed, setFailed] = useState<string | undefined>(undefined)
  const activeDefinition = useActiveDefinition(client, show)
  const picked = { app: text(values.app), job: text(values.job) }
  const impact = grantImpact(show, activeDefinition, picked)
  const { setApp } = picker
  const onValuesChange = useCallback(
    (next: FormValues) => {
      setValues(next)
      setApp(text(next.app))
    },
    [setApp],
  )
  const done = () => {
    onClose()
    return queryClient.invalidateQueries({ queryKey: ALL_OF(show.artifact_id) })
  }
  const grant = useMutation({
    mutationFn: () => client.grantJob(show.artifact_id, picked.app, picked.job),
    meta: { errorShownInline: true },
    onSuccess: (granted) => {
      toast.success(
        `${workflowName(show)} may now start ${granted.job_name} of ${granted.app_slug}.`,
      )
      return done()
    },
    onError: (error) => setFailed(`Nothing was granted: ${workflowError(error)}`),
  })
  const grantAndActivate = useMutation({
    mutationFn: (version: number) =>
      client.activate(show.artifact_id, version, [], '', show.active_activation_id ?? null, picked),
    meta: { errorShownInline: true },
    onSuccess: (activation) => {
      toast.success(
        `${workflowName(show)} may now start ${picked.job} of ${picked.app}, and version ${activation.version_number} is active.`,
      )
      return done()
    },
    onError: (error) => setFailed(`Nothing was granted or activated: ${workflowError(error)}`),
  })
  const busy = grant.isPending || grantAndActivate.isPending
  const replacing = show.job_grant ?? null
  const blockedReason = busy
    ? grantAndActivate.isPending
      ? 'Granting the job and activating the version…'
      : 'Granting the job…'
    : picker.blockedReason(values)
  const submit = (version: number | null) => {
    setFailed(undefined)
    if (version === null) grant.mutate()
    else grantAndActivate.mutate(version)
  }

  return (
    <DialogShell
      open
      title={replacing ? 'Change the job grant' : 'Grant a job'}
      onDismiss={onClose}
      dirty={forms.dirty}
      error={failed}
      actions={
        <>
          <Button type="button" variant="invisible" onClick={onClose}>
            Cancel
          </Button>
          {impact.activates !== null && (
            <Button
              type="button"
              variant="secondary"
              disabledReason={blockedReason}
              onClick={() => submit(null)}
            >
              {grant.isPending ? 'Granting…' : 'Grant only'}
            </Button>
          )}
          <Button
            type="button"
            disabledReason={blockedReason}
            onClick={() => submit(impact.activates)}
          >
            {impact.activates !== null
              ? grantAndActivate.isPending
                ? 'Granting and activating…'
                : `Grant and activate version ${impact.activates}`
              : grant.isPending
                ? 'Granting…'
                : 'Grant job'}
          </Button>
        </>
      }
    >
      <p>
        {replacing
          ? `It may start only one job. Granting another replaces ${replacing.job_name} of ${replacing.app_slug}.`
          : 'It may start only the job you grant, with the app’s service account rights. Pick the job its definition starts.'}
      </p>
      {impact.breaks && (
        <Note
          tone="warn"
          heading={`Version ${impact.breaks.version} is active and starts another job`}
        >
          {impact.activates !== null
            ? `Version ${impact.breaks.version} starts ${impact.breaks.job.job} of ${impact.breaks.job.app}. Grant ${picked.job} and activate version ${impact.activates} in one step, so version ${impact.breaks.version} keeps its job until then. Granting only would make its next run fail at once and pause the workflow.`
            : `Version ${impact.breaks.version} starts ${impact.breaks.job.job} of ${impact.breaks.job.app}. With ${picked.job} granted instead, its next run fails at once and the workflow pauses. Save and activate a version that starts ${picked.job} first, or keep the current job.`}
        </Note>
      )}
      {picker.appState}
      {picker.ready
        ? forms.body(
            {
              id: 'workflow-job-grant-form',
              title: 'Job',
              fields: picker.fields,
              values: initial,
              hideSubmit: true,
              onValuesChange,
              onSubmit: async () => {},
            },
            'workflow-job-grant-form',
          )
        : null}
      {picker.jobState}
    </DialogShell>
  )
}

function grantFacts(grant: WorkflowJobGrant, viewer: Viewer): Fact[] {
  return [
    {
      label: 'App',
      value: (
        <AppLink href={`/apps/detail/${encodeURIComponent(grant.app_slug)}`}>
          {grant.app_name?.trim() || grant.app_slug}
        </AppLink>
      ),
    },
    { label: 'Job', value: grant.job_name },
    {
      label: 'Runs as',
      value: grant.service_account_name?.trim() || grant.service_account_id,
    },
    {
      label: 'Granted by',
      value: personLabel(grant.granted_by_name, grant.granted_by_email, grant.granted_by, viewer),
    },
    { label: 'Granted', value: <Timestamp value={grant.granted_at} /> },
  ]
}

export function JobGrantSection({
  api,
  show,
  viewer,
  canGrant,
}: {
  api: ApiClient
  show: WorkflowShow
  viewer: Viewer
  canGrant: boolean
}) {
  const client = useMemo(() => workflowsApi(api), [api])
  const queryClient = useQueryClient()
  const router = useRouter()
  const search = useRouterState({ select: (state) => state.location.search }) as Record<
    string,
    unknown
  >
  const [granting, setGranting] = useState(false)
  const askedInUrl = canGrant && search.grant === GRANT_PARAM_VALUE
  const closeGrant = () => {
    setGranting(false)
    if (!askedInUrl) return
    const { pathname, searchStr, hash } = router.state.location
    const params = new URLSearchParams(searchStr)
    params.delete('grant')
    const query = params.toString()
    void router.navigate({
      href: `${pathname}${query ? `?${query}` : ''}${hash ? `#${hash}` : ''}`,
      replace: true,
      resetScroll: false,
    })
  }
  const [revoking, setRevoking] = useState(false)
  const [problem, setProblem] = useState<string | undefined>()
  const grant = show.job_grant ?? null
  const revoke = useMutation({
    mutationFn: () => client.revokeJob(show.artifact_id),
    meta: { errorShownInline: true },
    onSuccess: () => {
      setRevoking(false)
      setProblem(undefined)
      toast.success(`${workflowName(show)} may no longer start ${grant?.job_name ?? 'its job'}.`)
      return queryClient.invalidateQueries({ queryKey: SHOW_KEY(show.artifact_id) })
    },
    onError: (error) => setProblem(workflowError(error)),
  })

  return (
    <SectionCard
      id="workflow-job-grant"
      title="Job grant"
      description="A service workflow may start only the one service app job granted here."
      actions={
        canGrant ? (
          <>
            <Button
              type="button"
              variant="secondary"
              size="small"
              onClick={() => setGranting(true)}
            >
              {grant ? 'Change job…' : 'Grant job…'}
            </Button>
            {grant ? (
              <Button
                type="button"
                variant="danger"
                size="small"
                onClick={() => {
                  setProblem(undefined)
                  setRevoking(true)
                }}
              >
                Revoke…
              </Button>
            ) : null}
          </>
        ) : undefined
      }
    >
      {grant ? (
        <FactList facts={grantFacts(grant, viewer)} layout="properties" label="Job grant" />
      ) : (
        <p>
          No job granted. Every run stops at its first step until an admin grants the job its
          definition starts.
        </p>
      )}
      {granting || askedInUrl ? (
        <GrantDialog client={client} show={show} onClose={closeGrant} />
      ) : null}
      <ConfirmAction
        open={revoking}
        title="Revoke the job grant?"
        body={
          grant
            ? `${workflowName(show)} can no longer start ${grant.job_name} of ${grant.app_name?.trim() || grant.app_slug}. Every new run stops at its first step until an admin grants a job again.`
            : undefined
        }
        confirmLabel="Revoke job grant"
        busyLabel="Revoking…"
        busy={revoke.isPending}
        tone="danger"
        error={problem}
        onCancel={() => setRevoking(false)}
        onConfirm={() => revoke.mutate()}
      />
    </SectionCard>
  )
}
