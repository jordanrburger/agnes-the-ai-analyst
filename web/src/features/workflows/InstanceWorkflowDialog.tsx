import { Button } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import { useCallback, useState } from 'react'
import { CodeBlock, pluralize } from '../../patterns'
import { DialogShell } from '../../patterns/DialogShell'
import { useFormSections, type FormValues } from '../../patterns/FormPage'
import { toast } from '../../patterns/toast'
import type { WorkflowsApi } from './api'
import { workflowError } from './errors'
import {
  defaultGoal,
  defaultTitle,
  GOAL_MAX,
  instanceDefinition,
  MINUTES_MAX,
  SCHEDULE_PATTERN,
  type InstanceDraft,
  type Starts,
} from './instanceJob'
import { LIST_KEY } from './keys'
import { workflowPage } from './paths'
import { readinessHref } from './readiness'
import { useServiceJobs } from './ServiceJobPicker'
import { useBrand } from '../../brand'

const DEFAULT_MINUTES = 60

function text(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

function minutesOf(value: unknown): number | null {
  const n = typeof value === 'number' ? value : Number(text(value))
  return Number.isInteger(n) && n >= 1 && n <= MINUTES_MAX ? n : null
}

interface Created {
  id: string
  title: string
  job: string
  appName: string
  granted: boolean
  problem: string | null
}

function InstanceWorkflowForm({
  client,
  goal,
  onClose,
}: {
  client: WorkflowsApi
  goal: string
  onClose: () => void
}) {
  const brand = useBrand()
  const forms = useFormSections()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const picker = useServiceJobs(client, '')
  const initial: FormValues = {
    title: '',
    goal: goal.trim().slice(0, GOAL_MAX),
    app: '',
    job: '',
    starts: 'manual',
    schedule: '',
    minutes: DEFAULT_MINUTES,
  }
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
  const appName = picker.chosenApp?.name ?? text(values.app)
  const job = text(values.job)
  const starts: Starts = values.starts === 'schedule' ? 'schedule' : 'manual'
  const schedule = text(values.schedule).trim()
  const minutes = minutesOf(values.minutes)
  const draft: InstanceDraft = {
    app: text(values.app),
    appName,
    job,
    goal: text(values.goal),
    starts,
    schedule,
    minutes: minutes ?? DEFAULT_MINUTES,
  }
  const title = text(values.title).trim() || defaultTitle(appName, job)

  const create = useMutation({
    mutationFn: async (): Promise<Created> => {
      const saved = await client.create(instanceDefinition(draft), title, true)
      try {
        await client.grantJob(saved.artifact_id, draft.app, draft.job)
        return { id: saved.artifact_id, title, job, appName, granted: true, problem: null }
      } catch (error) {
        return {
          id: saved.artifact_id,
          title,
          job,
          appName,
          granted: false,
          problem: workflowError(error),
        }
      }
    },
    meta: { errorShownInline: true },
    onSuccess: (created) => {
      void queryClient.invalidateQueries({ queryKey: LIST_KEY })
      if (created.granted)
        toast.success(
          `“${created.title}” is saved as version 1 and may start ${created.job} of ${created.appName}. Nothing runs until you activate it.`,
        )
      else
        toast.warning(
          `“${created.title}” is saved as version 1, but it may not start its job yet: ${created.problem} Grant it under Settings → Job grant.`,
        )
      onClose()
      void navigate({
        href: created.granted
          ? readinessHref(created.id, null, true)
          : `${workflowPage(created.id, true)}?tab=settings`,
      })
    },
    onError: (error) => setFailed(`Nothing was saved: ${workflowError(error)}`),
  })

  const scheduleMissing = starts === 'schedule' && !new RegExp(SCHEDULE_PATTERN).test(schedule)
  const blockedReason = create.isPending
    ? 'Creating the workflow…'
    : (picker.blockedReason(values) ??
      (scheduleMissing
        ? schedule
          ? 'Fix the schedule shown under its field.'
          : 'Write when it runs, for example every 15m.'
        : minutes === null
          ? `Set a time limit between 1 and ${MINUTES_MAX} minutes.`
          : undefined))

  return (
    <DialogShell
      open
      title="New service workflow"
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
              create.mutate()
            }}
          >
            {create.isPending ? 'Creating…' : 'Create workflow'}
          </Button>
        </>
      }
    >
      <p>
        It runs as {brand.full} and starts one job of an app bound to a service account. Creating it
        saves version 1 and grants it that job; nothing runs until an admin activates it.
      </p>
      {picker.appState}
      {picker.ready
        ? forms.body(
            {
              id: 'instance-workflow',
              title: 'Service workflow',
              fields: [
                ...picker.fields,
                {
                  kind: 'select',
                  name: 'starts',
                  label: 'Starts',
                  required: true,
                  options: [
                    { value: 'manual', label: 'When an admin starts it' },
                    { value: 'schedule', label: 'On a schedule' },
                  ],
                },
                {
                  kind: 'text',
                  name: 'schedule',
                  label: 'Schedule',
                  required: true,
                  placeholder: 'every 15m',
                  visibleWhen: (current) => current.starts === 'schedule',
                  pattern: {
                    regex: SCHEDULE_PATTERN,
                    message:
                      'Write every 15m or more, every 2h, after 30m, or cron with five fields such as cron 0 5 * * *.',
                  },
                  help: 'For example every 15m, every 2h, after 30m (after the previous run ends) or cron 0 5 * * *.',
                },
                {
                  kind: 'number',
                  name: 'minutes',
                  label: 'Time limit (minutes)',
                  required: true,
                  min: 1,
                  max: MINUTES_MAX,
                  help: (current) => {
                    const chosen = picker.jobs.find((row) => row.name === text(current.job))
                    const own = chosen
                      ? ` The job stops itself after ${pluralize(Math.ceil(chosen.timeout_s / 60), 'minute')}.`
                      : ''
                    return `A run waits this long for the job; when it runs out, the job is stopped.${own}`
                  },
                },
                {
                  kind: 'text',
                  name: 'title',
                  label: 'Title',
                  maxLength: 500,
                  help: (current) =>
                    text(current.app) && text(current.job)
                      ? `Optional. Leave it empty to call it “${defaultTitle(appName, text(current.job))}”.`
                      : 'Optional. Leave it empty to name it after the app and the job.',
                },
                {
                  kind: 'text',
                  name: 'goal',
                  label: 'Goal',
                  maxLength: GOAL_MAX,
                  help: (current) =>
                    text(current.app) && text(current.job)
                      ? `Optional. Leave it empty for “${defaultGoal(appName, text(current.job))}”.`
                      : 'Optional. One sentence on what it keeps working.',
                },
                {
                  kind: 'readonly',
                  name: 'definition',
                  label: 'Definition it saves',
                  value: job ? (
                    <CodeBlock code={instanceDefinition(draft)} label="Definition it saves" wrap />
                  ) : (
                    'Pick an app and a job to see it.'
                  ),
                },
              ],
              values: initial,
              hideSubmit: true,
              onValuesChange,
              onSubmit: async () => {},
            },
            'instance-workflow',
          )
        : null}
      {picker.jobState}
    </DialogShell>
  )
}

export function InstanceWorkflowDialog({
  open,
  client,
  goal,
  onClose,
}: {
  open: boolean
  client: WorkflowsApi
  goal: string
  onClose: () => void
}) {
  if (!open) return null
  return <InstanceWorkflowForm client={client} goal={goal} onClose={onClose} />
}
