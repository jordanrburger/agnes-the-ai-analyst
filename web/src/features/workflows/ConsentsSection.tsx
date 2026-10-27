import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { ConfirmAction, IndexBody, Note, StatusMark, Timestamp, type Column } from '../../patterns'
import { SectionCard } from '../../patterns/SectionCard'
import { toast } from '../../patterns/toast'
import { workflowsApi } from './api'
import { isForbidden, workflowError } from './errors'
import { ALL_OF, CONSENTS_KEY } from './keys'
import {
  consentRequestsFor,
  consentStatus,
  isLive,
  operationsOf,
  personLabel,
  type ConsentRequest,
} from './present'
import type { Definition, Viewer, WorkflowConsent, WorkflowShow } from './types'

function sameConnection(a: string, b: string): boolean {
  return a.trim().toLowerCase() === b.trim().toLowerCase()
}

export function ConsentsSection({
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
  const consents = useQuery({
    queryKey: CONSENTS_KEY(id),
    queryFn: () => client.consents(id),
    retry: false,
  })
  const [lending, setLending] = useState<ConsentRequest | null>(null)
  const [withdrawing, setWithdrawing] = useState<WorkflowConsent | null>(null)
  const [lent, setLent] = useState<string[]>([])
  const [problem, setProblem] = useState<string | undefined>()

  const refresh = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: CONSENTS_KEY(id) }),
      queryClient.invalidateQueries({ queryKey: ALL_OF(id) }),
    ])

  const grant = useMutation({
    mutationFn: (request: ConsentRequest) =>
      client.grantConsent(id, { connection: request.connection, operations: request.operations }),
    onSuccess: (_row, request) => {
      setLent((current) => [...current, request.connection])
      setLending(null)
      setProblem(undefined)
      toast.success('Lent. The owner has to activate the workflow again.')
      return refresh()
    },
    onError: (error: unknown) => setProblem(workflowError(error)),
  })
  const revoke = useMutation({
    mutationFn: (consent: WorkflowConsent) => client.revokeConsent(id, consent.id),
    onSuccess: () => {
      setWithdrawing(null)
      setProblem(undefined)
      toast.success('Withdrawn. A running workflow is paused.')
      return refresh()
    },
    onError: (error: unknown) => setProblem(workflowError(error)),
  })

  const rows = useMemo(() => consents.data ?? [], [consents.data])
  const asked = useMemo(
    () =>
      consentRequestsFor(show.version?.definition as Definition | undefined, viewer).filter(
        (request) =>
          !lent.some((connection) => sameConnection(connection, request.connection)) &&
          !rows.some(
            (row) =>
              row.person_user_id === viewer.id &&
              isLive(row) &&
              sameConnection(row.connection_ref, request.connection),
          ),
      ),
    [show.version, viewer, rows, lent],
  )

  const columns: Column<WorkflowConsent>[] = [
    {
      id: 'who',
      header: 'Lent by',
      cell: (row) => personLabel(row.person_name, row.person_email, row.person_user_id, viewer),
    },
    { id: 'connection', header: 'Connection', cell: (row) => row.connection_ref },
    { id: 'may', header: 'It may', cell: (row) => operationsOf(row).join(', ') || '—' },
    {
      id: 'until',
      header: 'Valid until',
      cell: (row) =>
        row.expires_at ? <Timestamp value={row.expires_at} dateOnly /> : 'No end date',
    },
    { id: 'status', header: 'State', cell: (row) => <StatusMark {...consentStatus(row)} /> },
    {
      id: 'act',
      header: <span className="tw:sr-only">Actions</span>,
      cell: (row) =>
        isLive(row) && (row.person_user_id === viewer.id || isOwner) ? (
          <Button
            type="button"
            variant="danger"
            size="small"
            aria-label={`Withdraw the consent of ${personLabel(row.person_name, row.person_email, row.person_user_id, viewer)}`}
            onClick={() => {
              setProblem(undefined)
              setWithdrawing(row)
            }}
          >
            Withdraw
          </Button>
        ) : null,
    },
  ]

  const hidden = consents.isError && isForbidden(consents.error)
  if (hidden && asked.length === 0) return null

  return (
    <SectionCard
      id="workflow-consents"
      title="Consents"
      description="A person can lend their own connection to this workflow, only for what the definition asks. Lending or withdrawing means the owner activates the workflow again."
    >
      <div className="tw:flex tw:flex-col tw:gap-4">
        {asked.map((request) => (
          <Note
            key={request.connection}
            tone="warn"
            heading={`This workflow asks you to lend ${request.connection}`}
            action={{
              label: 'Lend it…',
              onClick: () => {
                setProblem(undefined)
                setLending(request)
              },
            }}
          >
            {`It would only be able to ${request.operations.join(', ')}${request.expires ? `, until ${request.expires}` : ''}.`}
          </Note>
        ))}
        {!hidden && (
          <IndexBody
            columns={columns}
            rows={consents.data}
            rowKey={(row) => row.id}
            state={
              consents.isPending
                ? 'loading'
                : consents.isError
                  ? 'failed'
                  : rows.length === 0
                    ? 'empty'
                    : 'ready'
            }
            messages={{
              loading: 'Loading consents…',
              empty: 'Nobody lends a connection to this workflow.',
              failed: consents.error ? workflowError(consents.error) : undefined,
            }}
          />
        )}
      </div>
      <ConfirmAction
        open={lending !== null}
        title={`Lend your ${lending?.connection ?? ''} connection?`}
        body={`This workflow will be able to ${lending?.operations.join(', ') ?? ''} as you, and nothing else. You can withdraw it at any time.`}
        confirmLabel="Lend connection"
        busyLabel="Lending…"
        busy={grant.isPending}
        tone="primary"
        error={problem}
        onCancel={() => setLending(null)}
        onConfirm={() => lending && grant.mutate(lending)}
      />
      <ConfirmAction
        open={withdrawing !== null}
        title="Withdraw this consent?"
        body="The workflow can no longer use this connection and is paused if it is running. The owner activates it again once a consent is back."
        confirmLabel="Withdraw"
        busyLabel="Withdrawing…"
        busy={revoke.isPending}
        tone="danger"
        error={problem}
        onCancel={() => setWithdrawing(null)}
        onConfirm={() => withdrawing && revoke.mutate(withdrawing)}
      />
    </SectionCard>
  )
}
