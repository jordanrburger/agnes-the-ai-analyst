import { Button, FormGroup, Label } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import {
  ConfirmAction,
  IndexSection,
  RowActions,
  SidePanel,
  type RowAction,
} from '../../../patterns'
import {
  merchantsKeys,
  type Merchant,
  type MerchantStatusBody,
  type MerchantsApi,
} from '../api/merchants'
import { errorText } from '../format'
import type { Toast } from '../shell/toast'
import { matchesMerchant, merchantColumns } from './columns'

type Mode = 'block' | 'promote'

type Reset = 'unblock' | 'demote'

interface Resetting {
  merchant: Merchant
  action: Reset
}

const RESET_TEXT: Record<Reset, { label: string; effect: string }> = {
  unblock: {
    label: 'Unblock',
    effect: 'Agents can pay this merchant again, within the usual wallet limits.',
  },
  demote: {
    label: 'Demote',
    effect: 'The merchant loses its own ceilings and falls back to the usual wallet limits.',
  },
}

interface Editing {
  merchant: Merchant
  mode: Mode
}

const DONE: Record<MerchantStatusBody['status'], string> = {
  blocked: 'Merchant blocked',
  promoted: 'Merchant promoted',
  observed: 'Merchant reset to observed',
}

function rowActions(
  m: Merchant,
  open: (mode: Mode) => void,
  reset: (action: Reset) => void,
  busy: boolean,
): RowAction[] {
  const name = m.display_name || m.origin
  const block: RowAction = {
    label: 'Block',
    tone: 'danger',
    title: `Block ${name}`,
    onClick: () => open('block'),
  }
  const promote: RowAction = {
    label: m.status === 'promoted' ? 'Edit ceilings' : 'Promote',
    title: `Promote ${name}`,
    onClick: () => open('promote'),
  }
  if (m.status === 'blocked')
    return [
      {
        label: 'Unblock',
        title: `Unblock ${name}`,
        disabled: busy,
        onClick: () => reset('unblock'),
      },
    ]
  if (m.status === 'promoted')
    return [
      promote,
      { label: 'Demote', title: `Demote ${name}`, disabled: busy, onClick: () => reset('demote') },
      block,
    ]
  return [promote, block]
}

function MerchantForm({
  editing,
  busy,
  error,
  onSubmit,
}: {
  editing: Editing
  busy: boolean
  error: string | null
  onSubmit: (body: MerchantStatusBody) => void
}) {
  const { merchant, mode } = editing
  const [reason, setReason] = useState('')
  const [daily, setDaily] = useState(merchant.daily_usd ?? '')
  const [monthly, setMonthly] = useState(merchant.monthly_usd ?? '')
  const ready =
    mode === 'block' ? reason.trim() !== '' : daily.trim() !== '' && monthly.trim() !== ''

  const submit = () => {
    if (mode === 'block') onSubmit({ status: 'blocked', reason: reason.trim() })
    else onSubmit({ status: 'promoted', daily_usd: daily.trim(), monthly_usd: monthly.trim() })
  }

  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      {mode === 'block' ? (
        <>
          <p>Agents can no longer pay this merchant until it is unblocked.</p>
          <FormGroup>
            <Label htmlFor="wallet-merchant-reason">
              Reason <Label.Required />
            </Label>
            <FormGroup.Textarea
              id="wallet-merchant-reason"
              value={reason}
              maxLength={500}
              onValueChange={setReason}
            />
          </FormGroup>
        </>
      ) : (
        <>
          <p>A promoted merchant gets its own daily and monthly spending ceilings in USD.</p>
          <FormGroup>
            <Label htmlFor="wallet-merchant-daily">
              Daily ceiling (USD) <Label.Required />
            </Label>
            <FormGroup.TextInput
              id="wallet-merchant-daily"
              inputMode="decimal"
              autoComplete="off"
              value={daily}
              onValueChange={setDaily}
            />
          </FormGroup>
          <FormGroup>
            <Label htmlFor="wallet-merchant-monthly">
              Monthly ceiling (USD) <Label.Required />
            </Label>
            <FormGroup.TextInput
              id="wallet-merchant-monthly"
              inputMode="decimal"
              autoComplete="off"
              value={monthly}
              onValueChange={setMonthly}
            />
          </FormGroup>
        </>
      )}
      {error && (
        <p role="alert" className="tw:text-destructive">
          {error}
        </p>
      )}
      <Button
        type="button"
        variant={mode === 'block' ? 'danger' : 'primary'}
        disabled={!ready || busy}
        onClick={submit}
      >
        {mode === 'block' ? 'Block merchant' : 'Promote merchant'}
      </Button>
    </div>
  )
}

export function MerchantsPanel({ client, toast }: { client: MerchantsApi; toast: Toast }) {
  const queryClient = useQueryClient()
  const [filter, setFilter] = useState('')
  const [editing, setEditing] = useState<Editing | null>(null)
  const [formError, setFormError] = useState<string | null>(null)
  const [resetting, setResetting] = useState<Resetting | null>(null)
  const merchants = useQuery({ queryKey: merchantsKeys.all, queryFn: client.list })

  const update = useMutation({
    mutationFn: ({ id, body }: { id: string; body: MerchantStatusBody; inForm: boolean }) =>
      client.setStatus(id, body),
    onSuccess: (_result, { body }) => {
      toast(DONE[body.status], 'success')
      setEditing(null)
      setResetting(null)
      return queryClient.invalidateQueries({ queryKey: merchantsKeys.all })
    },
    onError: (e: Error, { inForm }) => {
      if (inForm) setFormError(e.message)
      else {
        setResetting(null)
        toast('Update failed: ' + e.message, 'error')
      }
    },
  })

  const open = (merchant: Merchant, mode: Mode) => {
    setFormError(null)
    setEditing({ merchant, mode })
  }

  return (
    <>
      <IndexSection
        title="Merchants"
        query={{
          data: merchants.data,
          isPending: merchants.isPending,
          isError: merchants.isError,
          error: merchants.error,
        }}
        search={{
          label: 'Search merchants',
          placeholder: 'Search merchants…',
          value: filter,
          onChange: setFilter,
          matches: matchesMerchant,
        }}
        count={{ noun: 'merchant' }}
        body={{
          columns: merchantColumns(merchants.data),
          rowKey: (m) => m.id,
          rowActions: (m) => (
            <RowActions
              actions={rowActions(
                m,
                (mode) => open(m, mode),
                (action) => setResetting({ merchant: m, action }),
                update.isPending,
              )}
            />
          ),
          messages: {
            loading: 'Loading merchants…',
            empty: 'No merchant has been paid or seen yet.',
            nothingFound: `No merchants match "${filter}"`,
            failed: merchants.error
              ? 'Failed to load merchants: ' + errorText(merchants.error)
              : undefined,
          },
        }}
      />
      <SidePanel
        open={editing !== null}
        onOpenChange={(isOpen) => !isOpen && setEditing(null)}
        title={editing?.mode === 'block' ? 'Block merchant' : 'Promote merchant'}
        subtitle={editing ? editing.merchant.display_name || editing.merchant.origin : undefined}
      >
        {editing && (
          <MerchantForm
            key={`${editing.merchant.id}:${editing.mode}`}
            editing={editing}
            busy={update.isPending}
            error={formError}
            onSubmit={(body) => {
              setFormError(null)
              update.mutate({ id: editing.merchant.id, body, inForm: true })
            }}
          />
        )}
      </SidePanel>
      <ConfirmAction
        open={resetting !== null}
        title={
          resetting
            ? `${RESET_TEXT[resetting.action].label} ${resetting.merchant.display_name || resetting.merchant.origin}?`
            : ''
        }
        body={resetting ? RESET_TEXT[resetting.action].effect : undefined}
        confirmLabel={resetting ? RESET_TEXT[resetting.action].label : ''}
        busy={update.isPending}
        tone="primary"
        onCancel={() => setResetting(null)}
        onConfirm={() =>
          resetting &&
          update.mutate({
            id: resetting.merchant.id,
            body: { status: 'observed' },
            inForm: false,
          })
        }
      />
    </>
  )
}
