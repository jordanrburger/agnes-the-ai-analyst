import { Button, DateInput } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { ConfirmAction, IndexBody, Timestamp, type Column } from '../../patterns'
import type { PersonOption } from '../../patterns/PersonPicker'
import { SectionCard } from '../../patterns/SectionCard'
import { toast } from '../../patterns/toast'
import { workflowsApi } from './api'
import { isForbidden, workflowError } from './errors'
import { DEPUTIES_KEY } from './keys'
import { deputyDateBounds, endOfDay, personLabel } from './present'
import type { Viewer, WorkflowDeputy, WorkflowShow } from './types'
import { WorkflowPersonPicker } from './WorkflowPersonPicker'

export function DeputiesSection({
  api,
  show,
  viewer,
  isOwner,
}: {
  api: ApiClient
  show: WorkflowShow
  viewer: Viewer
  isOwner: boolean
}) {
  const client = useMemo(() => workflowsApi(api), [api])
  const queryClient = useQueryClient()
  const id = show.artifact_id
  const mayList = isOwner || show.viewer_is_deputy
  const deputies = useQuery({
    queryKey: DEPUTIES_KEY(id),
    queryFn: () => client.deputies(id),
    enabled: mayList,
    retry: false,
  })
  const [adding, setAdding] = useState(false)
  const [person, setPerson] = useState<PersonOption | null>(null)
  const [until, setUntil] = useState<Date | null>(null)
  const [removing, setRemoving] = useState<WorkflowDeputy | null>(null)
  const [problem, setProblem] = useState<string | undefined>()
  const rows = useMemo(() => deputies.data?.deputies, [deputies.data])
  const bounds = deputyDateBounds(new Date())

  const refresh = () => queryClient.invalidateQueries({ queryKey: DEPUTIES_KEY(id) })
  const close = () => {
    setAdding(false)
    setPerson(null)
    setUntil(null)
    setProblem(undefined)
  }

  const add = useMutation({
    mutationFn: () => client.setDeputy(id, person!.id, endOfDay(until!)),
    onSuccess: () => {
      close()
      toast.success('Deputy named')
      return refresh()
    },
    onError: (error: unknown) => setProblem(workflowError(error)),
  })
  const remove = useMutation({
    mutationFn: (deputy: WorkflowDeputy) => client.removeDeputy(id, deputy.deputy_user_id),
    onSuccess: () => {
      setRemoving(null)
      setProblem(undefined)
      toast.success('Deputy removed')
      return refresh()
    },
    onError: (error: unknown) => setProblem(workflowError(error)),
  })

  if (!mayList || (deputies.isError && isForbidden(deputies.error))) return null

  const name = (row: WorkflowDeputy) =>
    personLabel(row.deputy_name, row.deputy_email, row.deputy_user_id, viewer)
  const columns: Column<WorkflowDeputy>[] = [
    { id: 'who', header: 'Deputy', cell: name },
    { id: 'until', header: 'Until', cell: (row) => <Timestamp value={row.ends_at} dateOnly /> },
    {
      id: 'act',
      header: <span className="tw:sr-only">Actions</span>,
      cell: (row) =>
        isOwner ? (
          <Button
            type="button"
            variant="secondary"
            size="small"
            aria-label={`Remove ${name(row)} as deputy`}
            onClick={() => {
              setProblem(undefined)
              setRemoving(row)
            }}
          >
            Remove
          </Button>
        ) : null,
    },
  ]

  return (
    <SectionCard
      id="workflow-deputies"
      title="Deputies"
      description="A deputy can look at runs, pause and resume, settle an unknown outcome and answer approvals sent to the owner. A deputy never activates, cancels or starts runs, changes consents or acts with their own accounts."
      actions={
        isOwner ? (
          <Button type="button" variant="secondary" size="small" onClick={() => setAdding(true)}>
            Add deputy…
          </Button>
        ) : undefined
      }
    >
      <IndexBody
        columns={columns}
        rows={rows}
        rowKey={(row) => row.deputy_user_id}
        state={
          deputies.isPending
            ? 'loading'
            : deputies.isError
              ? 'failed'
              : rows?.length === 0
                ? 'empty'
                : 'ready'
        }
        messages={{
          loading: 'Loading deputies…',
          empty: 'No deputies. Only the owner can act on this workflow.',
          failed: deputies.error ? workflowError(deputies.error) : undefined,
        }}
      />
      <ConfirmAction
        open={adding}
        title="Add a deputy"
        body="A deputy always has an end date, at most a year ahead. The owner is told about everything a deputy does."
        confirmLabel="Add deputy"
        busyLabel="Adding…"
        busy={add.isPending}
        confirmDisabled={person === null || until === null}
        tone="primary"
        error={problem}
        initialFocusId="workflow-deputy-person"
        onCancel={close}
        onConfirm={() => add.mutate()}
      >
        <WorkflowPersonPicker
          api={api}
          id="workflow-deputy-person"
          label="Person to name as deputy"
          value={person}
          onChange={setPerson}
          taken={(candidate) =>
            candidate.id === show.owner_user_id
              ? 'The owner'
              : rows?.some((row) => row.deputy_user_id === candidate.id)
                ? 'Already a deputy'
                : null
          }
        />
        <DateInput
          aria-label="Deputy until"
          placeholder="Until (last day)"
          value={until}
          onValueChange={setUntil}
          startMonth={bounds.earliest}
          endMonth={bounds.latest}
          disabledDays={[{ before: bounds.earliest }, { after: bounds.latest }]}
        />
      </ConfirmAction>
      <ConfirmAction
        open={removing !== null}
        title="Remove this deputy?"
        body={`${removing ? name(removing) : ''} can no longer act on this workflow.`}
        confirmLabel="Remove deputy"
        busyLabel="Removing…"
        busy={remove.isPending}
        tone="danger"
        error={problem}
        onCancel={() => setRemoving(null)}
        onConfirm={() => removing && remove.mutate(removing)}
      />
    </SectionCard>
  )
}
