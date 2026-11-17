import { Button } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useCallback, useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { AppLink, ConfirmAction, FactList, Timestamp, type Fact } from '../../patterns'
import { DialogShell } from '../../patterns/DialogShell'
import { useFormSections, type FormValues } from '../../patterns/FormPage'
import { SectionCard } from '../../patterns/SectionCard'
import { toast } from '../../patterns/toast'
import { workflowsApi, type WorkflowsApi } from './api'
import { workflowError } from './errors'
import { suggestedJob } from './instanceJob'
import { SHOW_KEY } from './keys'
import { personLabel } from './present'
import { useServiceJobs } from './ServiceJobPicker'
import type { Viewer, WorkflowJobGrant, WorkflowShow } from './types'

function text(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

function workflowName(show: WorkflowShow): string {
  return show.title?.trim() || 'This workflow'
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
  const { setApp } = picker
  const onValuesChange = useCallback(
    (next: FormValues) => {
      setValues(next)
      setApp(text(next.app))
    },
    [setApp],
  )
  const grant = useMutation({
    mutationFn: () => client.grantJob(show.artifact_id, text(values.app), text(values.job)),
    meta: { errorShownInline: true },
    onSuccess: (granted) => {
      toast.success(
        `${workflowName(show)} may now start ${granted.job_name} of ${granted.app_slug}.`,
      )
      onClose()
      return queryClient.invalidateQueries({ queryKey: SHOW_KEY(show.artifact_id) })
    },
    onError: (error) => setFailed(`Nothing was granted: ${workflowError(error)}`),
  })
  const replacing = show.job_grant ?? null
  const blockedReason = grant.isPending ? 'Granting the job…' : picker.blockedReason(values)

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
          <Button
            type="button"
            disabledReason={blockedReason}
            onClick={() => {
              setFailed(undefined)
              grant.mutate()
            }}
          >
            {grant.isPending ? 'Granting…' : 'Grant job'}
          </Button>
        </>
      }
    >
      <p>
        {replacing
          ? `It may start only one job. Granting another replaces ${replacing.job_name} of ${replacing.app_slug}.`
          : 'It may start only the job you grant, with the app’s service account rights. Pick the job its definition starts.'}
      </p>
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
  const [granting, setGranting] = useState(false)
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
      description="An instance workflow may start only the one service app job granted here. The job runs with the app’s service account rights, never with the rights of the admin who granted it."
      actions={
        canGrant ? (
          <span className="tw:inline-flex tw:flex-wrap tw:gap-2">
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
          </span>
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
      {granting ? (
        <GrantDialog client={client} show={show} onClose={() => setGranting(false)} />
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
