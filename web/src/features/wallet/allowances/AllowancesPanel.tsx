import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useMemo, useState } from 'react'
import { IndexSection, RowActions, SidePanel } from '../../../patterns'
import {
  allowancesKeys,
  type Allowance,
  type AllowanceControlResult,
  type AllowancesApi,
} from '../api/allowances'
import { exposureApi, exposureKeys } from '../api/exposure'
import { peopleApi } from '../api/people'
import { errorText } from '../format'
import { ControlResultDialog } from '../shell/ControlResultDialog'
import { MUTED } from '../shell/StatusBadge'
import type { Toast } from '../shell/toast'
import { useInvalidateWallet } from '../shell/WalletHeaderActions'
import { useWalletApi } from '../shell/useWalletOverview'
import { ContainmentDialog, personLabel } from '../ui'
import { AllowanceForm, type AllowanceDraft } from './AllowanceForm'
import { ALLOWANCE_COLUMNS, matchesAllowance } from './columns'
import { allowanceControlState } from './controlState'
import { compareUtilisation, peakUtilisation } from './usage'

interface Editing {
  allowance: Allowance | null
}

interface Saving {
  draft: AllowanceDraft
  reason?: string
  wasFrozen: boolean
  expected?: string
  freezeOnly?: boolean
}

interface Freezing {
  draft: AllowanceDraft
  expected?: string
  freezeOnly: boolean
}

interface Shown {
  title: string
  result: AllowanceControlResult
}

const USAGE_NOTE =
  'Usage counts purchases by purchase date, UTC; pending means reserved or signed and not yet settled. What is left is not guaranteed: Spending Mandates, merchant limits and the wallet balance also limit what an agent can spend.'

export function AllowancesPanel({
  client,
  toast,
  canControl,
}: {
  client: AllowancesApi
  toast: Toast
  canControl: boolean
}) {
  const api = useWalletApi()
  const people = useMemo(() => peopleApi(api), [api])
  const queryClient = useQueryClient()
  const invalidateWallet = useInvalidateWallet()
  const [filter, setFilter] = useState('')
  const [byUtilisation, setByUtilisation] = useState(false)
  const [editing, setEditing] = useState<Editing | null>(null)
  const [formError, setFormError] = useState<string | null>(null)
  const [freezing, setFreezing] = useState<Freezing | null>(null)
  const [shown, setShown] = useState<Shown | null>(null)
  const allowances = useQuery({ queryKey: allowancesKeys.all, queryFn: client.list })
  const exposure = useQuery({
    queryKey: exposureKeys.get('user', freezing?.draft.user.id ?? ''),
    queryFn: () => exposureApi(api).get('user', freezing?.draft.user.id ?? ''),
    enabled: freezing !== null,
  })

  const sorted = useMemo(() => {
    if (!byUtilisation || !allowances.data) return allowances.data
    return [...allowances.data].sort((a, b) =>
      compareUtilisation(peakUtilisation(a), peakUtilisation(b)),
    )
  }, [allowances.data, byUtilisation])

  const save = useMutation({
    mutationFn: ({ draft, reason, expected, freezeOnly }: Saving) =>
      freezeOnly
        ? client.freeze(draft.user.id, { frozen: true, reason: reason ?? null })
        : client.set(draft.user.id, {
            daily_usd: draft.daily_usd,
            monthly_usd: draft.monthly_usd,
            frozen: draft.frozen,
            ...(reason ? { frozen_reason: reason } : {}),
            ...(expected ? { expected_updated_at: expected } : {}),
          }),
    onSuccess: (result, { reason, wasFrozen }) => {
      setEditing(null)
      setFreezing(null)
      if (reason) setShown({ title: 'Allowance frozen', result })
      else if (wasFrozen && !result.after.frozen) setShown({ title: 'Allowance unfrozen', result })
      else toast('Allowance saved', 'success')
      return Promise.all([
        invalidateWallet(),
        queryClient.invalidateQueries({ queryKey: allowancesKeys.all }),
      ])
    },
    onError: (e: Error) => setFormError(e.message),
  })

  const open = (allowance: Allowance | null) => {
    setFormError(null)
    save.reset()
    setEditing({ allowance })
  }

  const startFreeze = (draft: AllowanceDraft, freezeOnly: boolean, expected?: string) => {
    save.reset()
    setEditing(null)
    setFreezing({ draft: { ...draft, frozen: true }, freezeOnly, expected })
  }

  const submit = (draft: AllowanceDraft, current: Allowance | null) => {
    setFormError(null)
    const wasFrozen = current?.frozen ?? false
    const expected = current?.updated_at
    if (draft.frozen && !wasFrozen) startFreeze(draft, false, expected)
    else save.mutate({ draft, wasFrozen, expected })
  }

  const cancelFreeze = useCallback(() => {
    setFreezing(null)
    save.reset()
  }, [save])
  const closeResult = useCallback(() => setShown(null), [])

  return (
    <>
      <p className={`${MUTED} tw:text-sm`}>{USAGE_NOTE}</p>
      <IndexSection
        title="Spending Allowances"
        actions={
          <>
            <Button
              type="button"
              size="small"
              variant="secondary"
              aria-pressed={byUtilisation}
              onClick={() => setByUtilisation((on) => !on)}
            >
              Highest utilisation first
            </Button>
            {canControl && (
              <Button type="button" size="small" variant="primary" onClick={() => open(null)}>
                Set allowance
              </Button>
            )}
          </>
        }
        query={{
          data: sorted,
          isPending: allowances.isPending,
          isError: allowances.isError,
          error: allowances.error,
        }}
        search={{
          label: 'Search allowances by name or email',
          placeholder: 'Search by name or email…',
          value: filter,
          onChange: setFilter,
          matches: matchesAllowance,
        }}
        count={{ noun: 'allowance' }}
        empty={
          <p className={MUTED}>
            {`Nobody has a Spending Allowance yet. Agents buy only for people who have one${canControl ? ': use Set allowance to give someone a daily and monthly limit.' : '.'}`}
          </p>
        }
        body={{
          columns: ALLOWANCE_COLUMNS,
          rowKey: (a) => a.user.id,
          pinnedActions: canControl,
          rowActions: canControl
            ? (a) => (
                <RowActions
                  actions={[
                    {
                      label: 'Edit',
                      title: `Edit the allowance of ${personLabel(a.user)}`,
                      onClick: () => open(a),
                    },
                    ...(a.frozen || a.user.deleted
                      ? []
                      : [
                          {
                            label: 'Freeze',
                            title: `Freeze the allowance of ${personLabel(a.user)}`,
                            onClick: () =>
                              startFreeze(
                                {
                                  user: a.user,
                                  daily_usd: a.daily_usd,
                                  monthly_usd: a.monthly_usd,
                                  frozen: true,
                                },
                                true,
                              ),
                          },
                        ]),
                  ]}
                />
              )
            : undefined,
          messages: {
            loading: 'Loading allowances…',
            empty: 'Nobody has a Spending Allowance yet.',
            nothingFound: `No allowances match “${filter}”`,
            failed: allowances.error
              ? 'Failed to load allowances: ' + errorText(allowances.error)
              : undefined,
          },
        }}
      />
      {canControl && (
        <SidePanel
          open={editing !== null}
          onOpenChange={(isOpen) => !isOpen && setEditing(null)}
          title={editing?.allowance ? 'Edit allowance' : 'Set allowance'}
          subtitle={editing?.allowance ? personLabel(editing.allowance.user) : undefined}
        >
          {editing && (
            <AllowanceForm
              key={editing.allowance?.user.id ?? 'new'}
              allowance={editing.allowance}
              busy={save.isPending}
              error={formError}
              search={people.search}
              onSubmit={(draft) => submit(draft, editing.allowance)}
            />
          )}
        </SidePanel>
      )}
      {freezing && (
        <ContainmentDialog
          open
          control="freeze_person"
          scopeLabel={`${personLabel(freezing.draft.user)}’s Spending Allowance`}
          exposure={exposure.data}
          exposureError={exposure.isError ? errorText(exposure.error) : null}
          reasonRequired
          busy={save.isPending}
          error={save.isError ? errorText(save.error) : null}
          onCancel={cancelFreeze}
          onConfirm={(reason) =>
            save.mutate({
              draft: freezing.draft,
              reason,
              wasFrozen: false,
              expected: freezing.expected,
              freezeOnly: freezing.freezeOnly,
            })
          }
        />
      )}
      {shown && (
        <ControlResultDialog
          title={shown.title}
          before={allowanceControlState(shown.result.before)}
          after={allowanceControlState(shown.result.after)}
          exposureBefore={shown.result.exposure_before}
          exposure={shown.result.exposure}
          afterIsCurrent={shown.result.after_is_current}
          onClose={closeResult}
        />
      )}
    </>
  )
}
