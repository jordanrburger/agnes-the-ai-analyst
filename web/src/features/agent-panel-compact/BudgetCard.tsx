import { Button, ButtonInline, UsageBar } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { placeErrors } from '../../api/errorMessages'
import { ApiError } from '../../api/errors'
import { ConfirmAction, Note } from '../../patterns'
import { moreApi } from '../agent-settings/moreApi'
import {
  SERVER_FIELD,
  SERVER_FIELD_CODES,
  activeMandate,
  blankBudget,
  createRequest,
  editFormOf,
  fieldMessage,
  isRevisionConflict,
  mandateExpiry,
  mandateHeadline,
  spendingError,
  updateRequest,
  type BudgetField,
  type BudgetForm,
  type Mandate,
  type Refusal,
} from '../agent-settings/spendingModel'
import type { CompactPanelApi } from './api'
import { BudgetFields, type FieldErrors } from './BudgetFields'
import { CardFailed } from './CardFailed'
import { budgetFigures, budgetLabel, REFRESH_MS, spendableBudgets } from './model'
import { PanelCard } from './PanelCard'

const walletAbsent = (error: unknown) =>
  error instanceof ApiError && [403, 404, 501].includes(error.status)

const FORM_FIELDS: readonly BudgetField[] = ['amount', 'expires', 'cap', 'task']

type Draft =
  | { kind: 'create'; form: BudgetForm }
  | { kind: 'edit'; form: BudgetForm; mandate: Mandate }

export function BudgetCard({
  api,
  agentId,
  recipient = false,
  wallet = false,
}: {
  api: CompactPanelApi
  agentId: string
  recipient?: boolean
  wallet?: boolean
}) {
  const queryClient = useQueryClient()
  const client = useMemo(() => moreApi(api.client), [api.client])
  const budgetsKey = ['agent-panel-budgets', agentId] as const
  const budgets = useQuery({
    queryKey: budgetsKey,
    queryFn: () => api.budgets(agentId),
    select: (rows) => spendableBudgets(rows, Date.now()),
    refetchInterval: REFRESH_MS,
    retry: false,
  })
  const funding = useQuery({
    queryKey: [...budgetsKey, 'funding'],
    queryFn: () => client.funding(agentId),
    enabled: recipient && wallet,
    retry: false,
  })
  const [draft, setDraft] = useState<Draft | null>(null)
  const [local, setLocal] = useState<Refusal | null>(null)
  const [revoking, setRevoking] = useState<Mandate | null>(null)

  const refresh = () => queryClient.invalidateQueries({ queryKey: budgetsKey })
  const create = useMutation({
    mutationFn: (body: Parameters<typeof client.createMandate>[0]) => client.createMandate(body),
    onSuccess: async () => {
      await refresh()
      setDraft(null)
    },
    meta: {
      success: (made: unknown) => `Spending budget set: ${mandateHeadline(made as Mandate)}.`,
      errorShownInline: true,
    },
  })
  const update = useMutation({
    mutationFn: (change: { id: string; body: Parameters<typeof client.updateMandate>[1] }) =>
      client.updateMandate(change.id, change.body),
    onSuccess: async () => {
      await refresh()
      setDraft(null)
    },
    onError: (failure) => {
      if (!isRevisionConflict(failure)) return
      setDraft(null)
      void refresh()
    },
    meta: {
      success: (saved: unknown) => `Spending budget updated: ${mandateHeadline(saved as Mandate)}.`,
      errorShownInline: true,
    },
  })
  const revoke = useMutation({
    mutationFn: (id: string) => client.revokeMandate(id),
    onSuccess: async () => {
      await refresh()
      setRevoking(null)
    },
    meta: { success: 'Spending budget revoked.', errorShownInline: true },
  })

  const failure = create.error ?? update.error
  const placed = placeErrors(failure, SERVER_FIELD_CODES)
  const errors: FieldErrors = { period: fieldMessage(failure, placed.at('period')) }
  for (const field of FORM_FIELDS)
    errors[field] =
      local?.field === field ? local.error : fieldMessage(failure, placed.at(SERVER_FIELD[field]))
  const general =
    local && local.field === null ? local.error : placed.rest ? spendingError(failure) : ''
  const busy = create.isPending || update.isPending || revoke.isPending

  const clear = () => {
    create.reset()
    update.reset()
    revoke.reset()
    setLocal(null)
  }
  const open = (next: Draft | null) => {
    clear()
    setDraft(next)
  }

  const shown = budgets.data ?? []
  const standing = activeMandate(
    shown.filter((row) => row.agent_id === agentId),
    agentId,
  )
  if (budgets.isError && !walletAbsent(budgets.error))
    return (
      <PanelCard card="budget" title="Spending">
        <CardFailed
          message="Spending could not be loaded."
          onRetry={() => void budgets.refetch()}
        />
      </PanelCard>
    )
  if (budgets.isError || budgets.isPending || (recipient && wallet && funding.isPending))
    return null
  if (!wallet && shown.length === 0) return null
  const revokeTarget = revoking && standing?.id === revoking.id ? standing : null
  const shared = recipient && !standing && funding.data?.source === 'shared'
  const payer = funding.data?.payer_name || "the agent's owner"
  const first = shown[0]
  const summary = first
    ? budgetLabel(budgetFigures(first))
    : shared
      ? `Paid by ${payer}`
      : 'No spending budget'

  const submit = () => {
    if (!draft) return
    setLocal(null)
    if (draft.kind === 'create') {
      const request = createRequest(draft.form, agentId)
      if (request.body) create.mutate(request.body)
      else setLocal(request)
      return
    }
    const request = updateRequest(draft.form, draft.mandate)
    if (request.body) update.mutate({ id: draft.mandate.id, body: request.body })
    else setLocal(request)
  }

  const form = draft ? (
    <>
      <BudgetFields
        form={draft.form}
        creating={draft.kind === 'create'}
        errors={errors}
        onChange={(next) => {
          if (local || failure) clear()
          setDraft({ ...draft, form: next })
        }}
      />
      <div className="agent-panel-compact__actions">
        <Button variant="primary" size="small" disabled={busy} onClick={submit}>
          {create.isPending || update.isPending ? 'Saving…' : 'Save'}
        </Button>
        <Button variant="invisible" size="small" disabled={busy} onClick={() => open(null)}>
          Cancel
        </Button>
      </div>
    </>
  ) : null

  return (
    <PanelCard card="budget" title="Spending" expanded={draft !== null} summary={summary}>
      {shown.length > 0 ? (
        <ul className="agent-panel-compact__list">
          {shown.map((budget) => (
            <li key={budget.id} title={budget.task}>
              <UsageBar
                value={budgetFigures(budget).spentShare}
                label={budgetLabel(budgetFigures(budget))}
              />
            </li>
          ))}
        </ul>
      ) : null}
      {wallet && standing && draft?.kind !== 'edit' ? (
        <>
          <p className="agent-panel__quiet">{mandateExpiry(standing)}</p>
          <div className="agent-panel-compact__actions">
            <ButtonInline
              color="link"
              disabled={busy}
              onClick={() =>
                open({
                  kind: 'edit',
                  form: { ...editFormOf(standing), period: 'none' },
                  mandate: standing,
                })
              }
            >
              Edit
            </ButtonInline>
            <ButtonInline
              color="danger"
              disabled={busy}
              onClick={() => {
                clear()
                setRevoking(standing)
              }}
            >
              Revoke
            </ButtonInline>
          </div>
        </>
      ) : null}
      {wallet && !standing && draft?.kind !== 'create' ? (
        <>
          {shared ? (
            <>
              <p className="agent-panel-field__text" data-tone="body">
                Paid by {payer}.
              </p>
              {funding.data?.switched_from && funding.data.notice ? (
                <Note tone="warn">{funding.data.notice}</Note>
              ) : null}
            </>
          ) : (
            <p className="agent-panel-field__text" data-tone="body">
              No spending budget yet. This agent can buy nothing until you set one.
            </p>
          )}
          <div className="sched-list__more">
            <ButtonInline
              color="link"
              onClick={() => open({ kind: 'create', form: blankBudget(Date.now()) })}
            >
              {shared ? 'Use my own spending budget' : 'Set a spending budget'}
            </ButtonInline>
          </div>
        </>
      ) : null}
      {form}
      {general ? (
        <Note tone="danger" role="alert">
          {general}
        </Note>
      ) : null}
      <ConfirmAction
        open={revokeTarget !== null}
        title={revokeTarget ? `Revoke the ${mandateHeadline(revokeTarget)} spending budget?` : ''}
        body={
          recipient
            ? 'Your runs of this agent can no longer buy anything. A revoked spending budget cannot be turned back on; you would set a new one.'
            : 'Every purchase this agent and its tokens make is refused from now on. A revoked spending budget cannot be turned back on; you would set a new one.'
        }
        confirmLabel="Revoke"
        busyLabel="Revoking…"
        busy={revoke.isPending}
        error={revoke.error ? spendingError(revoke.error) : undefined}
        onCancel={() => {
          revoke.reset()
          setRevoking(null)
        }}
        onConfirm={() => revokeTarget && revoke.mutate(revokeTarget.id)}
      />
    </PanelCard>
  )
}
