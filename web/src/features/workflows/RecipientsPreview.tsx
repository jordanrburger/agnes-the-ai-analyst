import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { Note, ResultTable, StateView } from '../../patterns'
import { DialogShell } from '../../patterns/DialogShell'
import { pluralize } from '../../patterns/pluralize'
import type { WorkflowsApi } from './api'
import { workflowError } from './errors'
import { RECIPIENTS_PREVIEW_KEY } from './keys'
import type { RecipientsPreview } from './types'

interface Person {
  key: string
  name?: string | null
  email?: string | null
  phone?: string | null
}

export function recipientTable(people: readonly Person[]): {
  columns: string[]
  rows: (string | null)[][]
} {
  const fields: [string, keyof Person][] = [
    ['Key', 'key'],
    ['Name', 'name'],
    ['Email', 'email'],
    ['Phone', 'phone'],
  ]
  const shown = fields.filter(
    ([, field]) => field === 'key' || people.some((person) => Boolean(person[field])),
  )
  return {
    columns: shown.map(([label]) => label),
    rows: people.map((person) => shown.map(([, field]) => person[field] ?? '')),
  }
}

function headline(data: RecipientsPreview): string {
  return `${pluralize(data.count, 'person', 'people')} would be contacted now; a run contacts at most ${data.cap}.`
}

export function RecipientsPreviewDialog({
  open,
  client,
  workflowId,
  step,
  version,
  onClose,
}: {
  open: boolean
  client: WorkflowsApi
  workflowId: string
  step: string
  version: number | null
  onClose: () => void
}) {
  const preview = useQuery({
    queryKey: RECIPIENTS_PREVIEW_KEY(workflowId, step, version),
    queryFn: () => client.recipientsPreview(workflowId, step, version),
    enabled: open,
    retry: false,
    staleTime: 0,
  })
  const data = preview.data
  return (
    <DialogShell
      open={open}
      size="large"
      title="Who would be contacted"
      onDismiss={onClose}
      actions={
        <Button type="button" variant="invisible" onClick={onClose}>
          Close
        </Button>
      }
    >
      {preview.isPending ? (
        <StateView state="loading" message="Running the query…" />
      ) : preview.isError ? (
        <StateView
          state="failed"
          message={workflowError(preview.error)}
          action={
            <Button type="button" variant="secondary" onClick={() => void preview.refetch()}>
              Try again
            </Button>
          }
        />
      ) : data ? (
        <>
          <p>
            {headline(data)} Nothing was sent: this ran the step&apos;s query now, with your data
            access.
          </p>
          {data.over_cap ? (
            <Note tone="warn" role="status">
              A run now would stop before anyone is contacted: the list is longer than {data.cap}.
              Narrow the query or raise the step&apos;s max.
            </Note>
          ) : null}
          <ResultTable
            label="People the step would contact"
            {...recipientTable(data.recipients)}
            caption={
              data.count > data.recipients.length
                ? `The first ${data.recipients.length} of ${data.count}.`
                : undefined
            }
            empty="Nobody: the query returns no one to contact."
          />
          {data.skipped_count > 0 ? (
            <ResultTable
              label="Rows left out"
              columns={['Key', 'Why']}
              rows={data.skipped.map((row) => [row.key ?? '', row.reason])}
              caption={`${pluralize(data.skipped_count, 'row')} left out.`}
            />
          ) : null}
        </>
      ) : null}
    </DialogShell>
  )
}
