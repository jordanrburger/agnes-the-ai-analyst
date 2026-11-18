import { Button } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import {
  ConfirmAction,
  FactList,
  Note,
  Timestamp,
  type DetailSection,
  type Fact,
} from '../../patterns'
import { toast } from '../../patterns/toast'
import { workflowsApi } from './api'
import { workflowError } from './errors'
import { CONSENT_REQUEST_KEY } from './keys'
import { humanize } from './present'
import type { WorkflowConsent, WorkflowConsentAsk, WorkflowConsentRequest } from './types'

function whatOf(ask: Pick<WorkflowConsentAsk, 'kind' | 'name'>): string {
  return ask.kind === 'agent' ? `your agent ${ask.name}` : `your ${humanize(ask.name)} connection`
}

function titleOf(ask: Pick<WorkflowConsentAsk, 'kind' | 'name'>): string {
  return ask.kind === 'agent' ? `Your agent ${ask.name}` : `Your ${humanize(ask.name)} connection`
}

function thingOf(connection: string): string {
  return connection.toLowerCase().startsWith('agent:')
    ? `your agent ${connection.slice('agent:'.length)}`
    : `your ${humanize(connection)} connection`
}

function askFacts(ask: WorkflowConsentAsk): Fact[] {
  return [
    {
      label: 'Used by',
      value: ask.steps.length > 0 ? ask.steps.map((step) => step.label).join(', ') : '—',
    },
    ...(ask.kind === 'connection' ? [{ label: 'It may', value: ask.operations.join(', ') }] : []),
    ...(ask.expires_at
      ? [{ label: 'Asked until', value: <Timestamp value={ask.expires_at} dateOnly /> }]
      : []),
    {
      label: 'Lent',
      value: ask.consent ? (
        <>
          {'Since '}
          <Timestamp value={ask.consent.granted_at} />
        </>
      ) : (
        'Not yet'
      ),
    },
  ]
}

export function useConsentRequest(api: ApiClient, id: string) {
  const client = useMemo(() => workflowsApi(api), [api])
  const queryClient = useQueryClient()
  const [dialog, setDialog] = useState<'lend' | 'withdraw' | null>(null)
  const [lending, setLending] = useState<WorkflowConsentAsk | null>(null)
  const [withdrawing, setWithdrawing] = useState<WorkflowConsent | null>(null)
  const [problem, setProblem] = useState<string | undefined>()
  const refresh = () => queryClient.invalidateQueries({ queryKey: CONSENT_REQUEST_KEY(id) })

  const grant = useMutation({
    mutationFn: (ask: WorkflowConsentAsk) =>
      client.grantConsent(id, { connection: ask.connection, operations: ask.operations }),
    onSuccess: () => {
      setDialog(null)
      setProblem(undefined)
      toast.success('Lent. The owner activates the workflow again before it uses it.')
      return refresh()
    },
    onError: (error: unknown) => setProblem(workflowError(error)),
  })
  const revoke = useMutation({
    mutationFn: (consent: WorkflowConsent) => client.revokeConsent(id, consent.id),
    onSuccess: () => {
      setDialog(null)
      setProblem(undefined)
      toast.success('Withdrawn. If the workflow was running, it is paused.')
      return refresh()
    },
    onError: (error: unknown) => setProblem(workflowError(error)),
  })

  const lend = (ask: WorkflowConsentAsk) => {
    setProblem(undefined)
    setLending(ask)
    setDialog('lend')
  }
  const withdraw = (consent: WorkflowConsent) => {
    setProblem(undefined)
    setWithdrawing(consent)
    setDialog('withdraw')
  }

  const sections = (request: WorkflowConsentRequest): DetailSection[] => [
    ...request.asks.map((ask) => ({
      id: `ask-${ask.connection}`,
      title: titleOf(ask),
      description: ask.disclosure,
      actions: ask.consent ? (
        <Button
          type="button"
          variant="danger"
          size="small"
          aria-label={`Withdraw ${whatOf(ask)}`}
          onClick={() => ask.consent && withdraw(ask.consent)}
        >
          Withdraw…
        </Button>
      ) : (
        <Button
          type="button"
          variant="primary"
          size="small"
          aria-label={`Lend ${whatOf(ask)}`}
          onClick={() => lend(ask)}
        >
          Lend…
        </Button>
      ),
      body: <FactList facts={askFacts(ask)} layout="properties" label={`About ${whatOf(ask)}`} />,
    })),
    ...((request.other_consents ?? []).length > 0
      ? [
          {
            id: 'still-lent',
            title: 'Still lent',
            description:
              'The workflow no longer asks for these. Withdraw them if you want them back.',
            body: (
              <FactList
                layout="properties"
                label="Still lent"
                facts={(request.other_consents ?? []).map((consent) => ({
                  label: thingOf(consent.connection_ref),
                  value: (
                    <Button
                      type="button"
                      variant="danger"
                      size="small"
                      aria-label={`Withdraw ${thingOf(consent.connection_ref)}`}
                      onClick={() => withdraw(consent)}
                    >
                      Withdraw…
                    </Button>
                  ),
                }))}
              />
            ),
          },
        ]
      : []),
  ]

  const notes = (request: WorkflowConsentRequest) =>
    request.asks.length > 0 && request.asks.every((ask) => ask.consent) ? (
      <Note tone="neutral" heading="You lend everything this workflow asks for">
        The owner activates the workflow again before its runs use it. You can withdraw it at any
        time.
      </Note>
    ) : null

  const dialogs = (
    <>
      <ConfirmAction
        open={dialog === 'lend' && lending !== null}
        title={lending ? `Lend ${whatOf(lending)}?` : 'Lend it?'}
        body={
          lending
            ? `${lending.disclosure} It is used only by ${
                lending.steps.map((step) => step.label).join(', ') || 'the steps that ask for it'
              }. You can withdraw it at any time.`
            : ''
        }
        confirmLabel={lending?.kind === 'agent' ? 'Lend agent' : 'Lend connection'}
        busyLabel="Lending…"
        busy={grant.isPending}
        tone="primary"
        error={problem}
        onCancel={() => setDialog(null)}
        onConfirm={() => lending && grant.mutate(lending)}
      />
      <ConfirmAction
        open={dialog === 'withdraw' && withdrawing !== null}
        title={withdrawing ? `Withdraw ${thingOf(withdrawing.connection_ref)}?` : 'Withdraw it?'}
        body="The workflow can no longer use it and is paused if it is running. Its owner activates it again once you lend it again."
        confirmLabel="Withdraw"
        busyLabel="Withdrawing…"
        busy={revoke.isPending}
        tone="danger"
        error={problem}
        onCancel={() => setDialog(null)}
        onConfirm={() => withdrawing && revoke.mutate(withdrawing)}
      />
    </>
  )

  return { sections, notes, dialogs }
}
