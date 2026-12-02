import { useQuery, useQueryClient } from '@tanstack/react-query'
import { createFileRoute, useRouter } from '@tanstack/react-router'
import { useEffect, useMemo } from 'react'
import { ApiError } from '../../api/errors'
import { workflowsApi, type WorkflowsApi } from '../../features/workflows/api'
import { workflowError } from '../../features/workflows/errors'
import { FormReceipts } from '../../features/workflows/FormReceipts'
import { formAnswers, formFields, formValues } from '../../features/workflows/formStart'
import { FORM_KEY, FORM_RUNS_KEY, RUNS_KEY } from '../../features/workflows/keys'
import type { WorkflowForm } from '../../features/workflows/types'
import { LoadFailed, Note, StateView } from '../../patterns'
import { FormPage, type FormValues } from '../../patterns/FormPage'
import { toast } from '../../patterns/toast'
import { searchFlag } from '../../searchParams'
import { useValidatedSearch } from '../../useValidatedSearch'

function versionOf(raw: unknown): number | undefined {
  const value = typeof raw === 'number' ? raw : typeof raw === 'string' ? Number(raw) : Number.NaN
  return Number.isInteger(value) && value >= 1 ? value : undefined
}

async function versionForm(
  client: WorkflowsApi,
  id: string,
  version: number,
): Promise<WorkflowForm> {
  const shown = await client.show(id, version)
  const fields = shown.version?.form_fields
  if (!fields) throw new Error(`Version ${version} does not start from a form.`)
  const definition = (shown.version?.definition ?? {}) as { workflow?: unknown; goal?: unknown }
  return {
    artifact_id: id,
    title: shown.title ?? null,
    workflow: typeof definition.workflow === 'string' ? definition.workflow : null,
    goal: typeof definition.goal === 'string' ? definition.goal : null,
    activation_id: '',
    schema_digest: '',
    fields,
    can_submit: shown.paused == null,
    can_open_workflow: true,
  }
}

export const Route = createFileRoute('/workflows/$artifact_id_/form')({
  validateSearch: (raw: Record<string, unknown>): { test?: true; version?: number } => {
    if (!searchFlag(raw.test)) return {}
    const version = versionOf(raw.version)
    return version === undefined ? { test: true } : { test: true, version }
  },
  remountDeps: ({ params }) => params.artifact_id,
  component: WorkflowFormRoute,
})

function formChanged(error: unknown): boolean {
  if (!(error instanceof ApiError) || error.status !== 409) return false
  const detail = error.detail as { error?: string } | undefined
  return detail?.error === 'form_changed'
}

function WorkflowFormRoute() {
  const { artifact_id: id } = Route.useParams()
  const { test, version } = useValidatedSearch(Route)
  const router = useRouter()
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => workflowsApi(api), [api])
  const queryClient = useQueryClient()
  const query = useQuery({
    queryKey: version === undefined ? FORM_KEY(id) : [...FORM_KEY(id), 'version', version],
    queryFn: () => (version === undefined ? client.form(id) : versionForm(client, id, version)),
    retry: false,
  })
  const receipts = useQuery({
    queryKey: FORM_RUNS_KEY(id),
    queryFn: () => client.formRuns(id),
    enabled: query.isSuccess && version === undefined,
    retry: false,
  })

  useEffect(() => {
    document.title = `${query.data?.title ?? 'Workflow form'} — ${bootstrap.instance.name}`
  }, [query.data?.title, bootstrap.instance.name])

  const submit = async (form: WorkflowForm, values: FormValues) => {
    const input = formAnswers(form.fields, values)
    if (test) {
      const started =
        version === undefined
          ? client.startTestRun(id, undefined, input)
          : client.startVersionTest(id, version, input)
      const run = await started.catch((error: unknown) => {
        throw new Error(workflowError(error), { cause: error })
      })
      toast.success(
        version === undefined ? 'Test run started' : `Test run of version ${version} started`,
      )
      await queryClient.invalidateQueries({ queryKey: RUNS_KEY(id) })
      void router.navigate({
        href: `/workflows/${encodeURIComponent(id)}?tab=runs&run=${encodeURIComponent(run.id)}`,
        ignoreBlocker: true,
      })
      return
    }
    const key = crypto.randomUUID()
    for (let attempt = 0; ; attempt += 1) {
      try {
        const sent = await client.submitForm(id, {
          activation_id: form.activation_id,
          input,
          idempotency_key: key,
        })
        await queryClient.invalidateQueries({ queryKey: FORM_RUNS_KEY(id) })
        if (form.can_open_workflow) {
          toast.success(sent.created ? 'Run started' : 'That submission was already sent')
          await queryClient.invalidateQueries({ queryKey: RUNS_KEY(id) })
          void router.navigate({
            href: `/workflows/${encodeURIComponent(id)}?tab=runs&run=${encodeURIComponent(sent.run_id)}`,
            ignoreBlocker: true,
          })
          return
        }
        toast.success(sent.created ? 'Submitted' : 'That submission was already sent')
        return
      } catch (error) {
        if (error instanceof TypeError && attempt < 2) continue
        if (formChanged(error)) {
          await queryClient.invalidateQueries({ queryKey: FORM_KEY(id) })
          throw new Error(
            'The form changed while you were filling it in. It has been reloaded: check your answers and send again.',
            { cause: error },
          )
        }
        throw new Error(workflowError(error), { cause: error })
      }
    }
  }

  return (
    <FormPage<WorkflowForm>
      query={query}
      width="narrow"
      header={(form) => ({
        eyebrow: test
          ? version === undefined
            ? 'Test run'
            : `Test run · version ${version}`
          : 'Workflow form',
        title: form.title?.trim() || form.workflow || 'Start a workflow',
        subtitle: form.goal ?? undefined,
        back:
          test || form.can_open_workflow
            ? { href: `/workflows/${encodeURIComponent(id)}`, label: 'Back to the workflow' }
            : undefined,
      })}
      notes={(form) =>
        form.can_submit ? null : (
          <Note tone="warn" heading="This workflow is paused">
            It cannot be started until its owner resumes it.
          </Note>
        )
      }
      sections={(form) => [
        {
          id: 'start',
          title: test ? 'Test run' : 'Start',
          description:
            !test && form.can_open_workflow
              ? 'Your answers start a run with the owner’s rights, and Submit opens it so you can watch it.'
              : 'Your answers start a run with the owner’s rights. You see its result as a receipt, not the run itself.',
          fields: formFields(form.fields),
          values: formValues(form.fields),
          revision: `${form.activation_id}:${receipts.data?.length ?? 0}`,
          submitLabel: test ? 'Start test run' : 'Submit',
          submitDisabled: !test && !form.can_submit,
          onSubmit: (values: FormValues) => submit(form, values),
        },
        ...(test
          ? []
          : [
              {
                id: 'submissions',
                title: 'Your submissions',
                body: () => <FormReceipts receipts={receipts.data} failed={receipts.isError} />,
              },
            ]),
      ]}
      loading="Loading form…"
      failed={
        query.error instanceof ApiError &&
        (query.error.status === 404 || query.error.status === 403) ? (
          <StateView
            state="not_found"
            message="This form does not exist, is not open to you, or its workflow is not active."
          />
        ) : (
          <LoadFailed what="the form" query={query} />
        )
      }
    />
  )
}
