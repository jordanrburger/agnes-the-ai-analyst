import { Button, Checkbox, FormGroup, Label } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { IndexSection, RowActions, SidePanel } from '../../../patterns'
import {
  allowancesKeys,
  type Allowance,
  type AllowanceBody,
  type AllowancesApi,
} from '../api/allowances'
import { errorText } from '../format'
import type { Toast } from '../shell/toast'
import { ALLOWANCE_COLUMNS, matchesAllowance } from './columns'

interface Editing {
  allowance: Allowance | null
}

function AllowanceForm({
  allowance,
  busy,
  error,
  onSubmit,
}: {
  allowance: Allowance | null
  busy: boolean
  error: string | null
  onSubmit: (userId: string, body: AllowanceBody) => void
}) {
  const [user, setUser] = useState(allowance?.user.email ?? allowance?.user.id ?? '')
  const [daily, setDaily] = useState(allowance?.daily_usd ?? '')
  const [monthly, setMonthly] = useState(allowance?.monthly_usd ?? '')
  const [frozen, setFrozen] = useState(allowance?.frozen ?? false)
  const ready = user.trim() !== '' && daily.trim() !== '' && monthly.trim() !== ''

  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      <FormGroup>
        <Label htmlFor="wallet-allowance-user">
          Email <Label.Required />
        </Label>
        <FormGroup.TextInput
          id="wallet-allowance-user"
          type="email"
          autoComplete="off"
          disabled={allowance !== null}
          value={user}
          onValueChange={setUser}
        />
      </FormGroup>
      <FormGroup>
        <Label htmlFor="wallet-allowance-daily">
          Daily limit (USD) <Label.Required />
        </Label>
        <FormGroup.TextInput
          id="wallet-allowance-daily"
          inputMode="decimal"
          autoComplete="off"
          value={daily}
          onValueChange={setDaily}
        />
      </FormGroup>
      <FormGroup>
        <Label htmlFor="wallet-allowance-monthly">
          Monthly limit (USD) <Label.Required />
        </Label>
        <FormGroup.TextInput
          id="wallet-allowance-monthly"
          inputMode="decimal"
          autoComplete="off"
          value={monthly}
          onValueChange={setMonthly}
        />
      </FormGroup>
      <Checkbox
        id="wallet-allowance-frozen"
        aria-label="Frozen"
        checked={frozen}
        onCheckedChange={(checked) => setFrozen(checked === true)}
        description="Frozen: this user's agents cannot make new Wallet Purchases"
      />
      {error && (
        <p role="alert" className="tw:text-destructive">
          {error}
        </p>
      )}
      <Button
        type="button"
        variant="primary"
        disabled={!ready || busy}
        onClick={() =>
          onSubmit(allowance ? allowance.user.id : user.trim(), {
            daily_usd: daily.trim(),
            monthly_usd: monthly.trim(),
            frozen,
          })
        }
      >
        Save allowance
      </Button>
    </div>
  )
}

export function AllowancesPanel({ client, toast }: { client: AllowancesApi; toast: Toast }) {
  const queryClient = useQueryClient()
  const [filter, setFilter] = useState('')
  const [editing, setEditing] = useState<Editing | null>(null)
  const [formError, setFormError] = useState<string | null>(null)
  const allowances = useQuery({ queryKey: allowancesKeys.all, queryFn: client.list })

  const save = useMutation({
    mutationFn: ({ userId, body }: { userId: string; body: AllowanceBody }) =>
      client.set(userId, body),
    onSuccess: () => {
      toast('Allowance saved', 'success')
      setEditing(null)
      return queryClient.invalidateQueries({ queryKey: allowancesKeys.all })
    },
    onError: (e: Error) => setFormError(e.message),
  })

  const open = (allowance: Allowance | null) => {
    setFormError(null)
    setEditing({ allowance })
  }

  return (
    <>
      <IndexSection
        title="Spending allowances"
        actions={
          <Button type="button" size="small" variant="primary" onClick={() => open(null)}>
            Set allowance
          </Button>
        }
        query={{
          data: allowances.data,
          isPending: allowances.isPending,
          isError: allowances.isError,
          error: allowances.error,
        }}
        search={{
          label: 'Search allowances by email or name',
          placeholder: 'Search by email or name…',
          value: filter,
          onChange: setFilter,
          matches: matchesAllowance,
        }}
        count={{ noun: 'allowance' }}
        body={{
          columns: ALLOWANCE_COLUMNS,
          rowKey: (a) => a.user.id,
          rowActions: (a) => (
            <RowActions
              actions={[
                {
                  label: 'Edit',
                  title: `Edit ${a.user.email ?? a.user.id}`,
                  onClick: () => open(a),
                },
              ]}
            />
          ),
          messages: {
            loading: 'Loading allowances…',
            empty: 'No user has a spending allowance yet.',
            nothingFound: `No allowances match "${filter}"`,
            failed: allowances.error
              ? 'Failed to load allowances: ' + errorText(allowances.error)
              : undefined,
          },
        }}
      />
      <SidePanel
        open={editing !== null}
        onOpenChange={(isOpen) => !isOpen && setEditing(null)}
        title={editing?.allowance ? 'Edit allowance' : 'Set allowance'}
        subtitle={
          editing?.allowance
            ? (editing.allowance.user.email ?? editing.allowance.user.id)
            : undefined
        }
      >
        {editing && (
          <AllowanceForm
            key={editing.allowance?.user.id ?? 'new'}
            allowance={editing.allowance}
            busy={save.isPending}
            error={formError}
            onSubmit={(userId, body) => {
              setFormError(null)
              save.mutate({ userId, body })
            }}
          />
        )}
      </SidePanel>
    </>
  )
}
