import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useState } from 'react'
import type { OverflowMenuItem } from '../../../patterns'
import { allowancesApi, allowancesKeys, type AllowanceControlResult } from '../api/allowances'
import { exposureApi, exposureKeys, type ExposureScope } from '../api/exposure'
import { merchantsApi, merchantsKeys, type MerchantControlResult } from '../api/merchants'
import { purchasesKeys } from '../api/purchases'
import { errorText } from '../format'
import { ControlResultDialog } from '../shell/ControlResultDialog'
import { useInvalidateWallet } from '../shell/WalletHeaderActions'
import { useWalletApi } from '../shell/useWalletOverview'
import {
  ContainmentDialog,
  MERCHANT_STATUS_TEXT,
  personLabel,
  stateText,
  utcText,
  type ContainmentControl,
  type ControlState,
  type ExposureView,
} from '../ui'
import {
  MANDATES_KEY,
  purchaseDetailApi,
  type MandateControlResult,
  type MandateState,
  type PurchaseDetail,
} from './api'
import { merchantName } from './sections'

type Control = Extract<ContainmentControl, 'revoke_mandate' | 'block_merchant' | 'freeze_person'>

interface Shown {
  title: string
  before: ControlState
  after: ControlState
  exposureBefore: ExposureView
  exposure: ExposureView
  afterIsCurrent: boolean
}

function when(at: string | null | undefined): string | null {
  return at ? utcText(at) : null
}

function mandateState(state: MandateState): ControlState {
  return {
    status: state.status,
    reason: state.revoke_reason,
    revoked_by: state.revoked_by ? personLabel(state.revoked_by) : null,
    revoked_at: when(state.revoked_at),
  }
}

function merchantState(state: MerchantControlResult['after']): ControlState {
  return {
    status: stateText(MERCHANT_STATUS_TEXT, state.status),
    reason: state.status_reason,
    changed_by: state.status_changed_by ? personLabel(state.status_changed_by) : null,
    changed_at: when(state.status_changed_at),
  }
}

function allowanceState(state: AllowanceControlResult['before']): ControlState {
  if (!state) return {}
  return {
    frozen: state.frozen ? 'Yes' : 'No',
    reason: state.frozen_reason,
    frozen_by: state.frozen_by ? personLabel(state.frozen_by) : null,
    frozen_at: when(state.frozen_at),
  }
}

function useContainmentData(purchase: PurchaseDetail | undefined, enabled: boolean) {
  const api = useWalletApi()
  const allowances = useQuery({
    queryKey: allowancesKeys.all,
    queryFn: () => allowancesApi(api).list(),
    enabled: enabled && purchase !== undefined,
  })
  const merchants = useQuery({
    queryKey: merchantsKeys.all,
    queryFn: () => merchantsApi(api).list(),
    enabled: enabled && purchase !== undefined,
  })
  const allowance =
    !purchase || purchase.funding_user.deleted
      ? undefined
      : allowances.data?.find((a) => a.user.id === purchase.funding_user.id)
  const merchant = purchase
    ? merchants.data?.find((m) => m.id === purchase.merchant?.id)
    : undefined
  return { allowance, merchant }
}

function exposureTarget(control: Control, purchase: PurchaseDetail): [ExposureScope, string] {
  if (control === 'revoke_mandate') return ['mandate', purchase.mandate_id]
  if (control === 'block_merchant') return ['merchant', purchase.merchant?.id ?? '']
  return ['user', purchase.funding_user.id]
}

export function usePurchaseControls(purchase: PurchaseDetail | undefined, canControl: boolean) {
  const api = useWalletApi()
  const queryClient = useQueryClient()
  const invalidateWallet = useInvalidateWallet()
  const { allowance, merchant } = useContainmentData(purchase, canControl)
  const [control, setControl] = useState<Control | null>(null)
  const [shown, setShown] = useState<Shown | null>(null)
  const [scope, scopeId] = purchase
    ? exposureTarget(control ?? 'revoke_mandate', purchase)
    : (['mandate', ''] as const)
  const exposure = useQuery({
    queryKey: exposureKeys.get(scope, scopeId),
    queryFn: () => exposureApi(api).get(scope, scopeId),
    enabled: control !== null,
  })

  const run = useMutation({
    meta: { success: { inPlace: true }, errorShownInline: true },
    mutationFn: async ({ kind, reason }: { kind: Control; reason: string }): Promise<Shown> => {
      if (!purchase) throw new Error('This purchase is not loaded.')
      if (kind === 'revoke_mandate') {
        const r: MandateControlResult = await purchaseDetailApi(api).revokeMandate(
          purchase.mandate_id,
          reason,
        )
        return {
          title: 'Mandate revoked',
          before: mandateState(r.before),
          after: mandateState(r.after),
          exposureBefore: r.exposure_before,
          exposure: r.exposure,
          afterIsCurrent: r.after_is_current,
        }
      }
      if (kind === 'block_merchant') {
        const r = await merchantsApi(api).setStatus(purchase.merchant?.id ?? '', {
          status: 'blocked',
          reason,
        })
        return {
          title: 'Merchant blocked',
          before: merchantState(r.before),
          after: merchantState(r.after),
          exposureBefore: r.exposure_before,
          exposure: r.exposure,
          afterIsCurrent: r.after_is_current,
        }
      }
      if (!allowance) throw new Error('This Funding User has no Spending Allowance.')
      const r = await allowancesApi(api).freeze(purchase.funding_user.id, { frozen: true, reason })
      return {
        title: 'Funding User frozen',
        before: allowanceState(r.before),
        after: allowanceState(r.after),
        exposureBefore: r.exposure_before,
        exposure: r.exposure,
        afterIsCurrent: r.after_is_current,
      }
    },
    onSuccess: (result, { kind }) => {
      setControl(null)
      setShown(result)
      const affected =
        kind === 'revoke_mandate'
          ? MANDATES_KEY
          : kind === 'block_merchant'
            ? merchantsKeys.all
            : allowancesKeys.all
      return Promise.all([
        invalidateWallet(),
        queryClient.invalidateQueries({ queryKey: purchasesKeys.all }),
        queryClient.invalidateQueries({ queryKey: affected }),
      ])
    },
  })

  const cancel = useCallback(() => {
    setControl(null)
    run.reset()
  }, [run])
  const closeResult = useCallback(() => setShown(null), [])
  const open = (kind: Control) => {
    run.reset()
    setControl(kind)
  }

  const canRevoke = canControl && purchase?.mandate?.status === 'active'
  const canBlock = canControl && merchant !== undefined && merchant.status !== 'blocked'
  const canFreeze = canControl && allowance !== undefined && !allowance.frozen
  const merchantLabel = purchase ? (merchantName(purchase) ?? '') : ''
  const personText = purchase ? personLabel(purchase.funding_user) : ''
  const scopeLabel: Record<Control, string> = {
    revoke_mandate: `the Spending Mandate “${purchase?.mandate?.task || purchase?.mandate_id}”`,
    block_merchant: `the Merchant ${merchantLabel}`.trim(),
    freeze_person: `${personText}’s Spending Allowance`,
  }

  const menu: OverflowMenuItem[] = [
    ...(canRevoke
      ? [
          {
            label: "Revoke this purchase's mandate",
            danger: true,
            onSelect: () => open('revoke_mandate'),
          },
        ]
      : []),
    ...(canBlock
      ? [
          {
            label: `Block merchant ${merchantLabel}`.trim(),
            danger: true,
            onSelect: () => open('block_merchant'),
          },
        ]
      : []),
    ...(canFreeze
      ? [
          {
            label: `Freeze ${personText}’s allowance`,
            danger: true,
            onSelect: () => open('freeze_person'),
          },
        ]
      : []),
  ]

  const dialogs = (
    <>
      {control && (
        <ContainmentDialog
          open
          control={control}
          scopeLabel={scopeLabel[control]}
          exposure={exposure.data}
          exposureError={exposure.isError ? errorText(exposure.error) : null}
          reasonRequired
          busy={run.isPending}
          error={run.isError ? errorText(run.error) : null}
          onCancel={cancel}
          onConfirm={(reason) => run.mutate({ kind: control, reason })}
        />
      )}
      {shown && (
        <ControlResultDialog
          title={shown.title}
          before={shown.before}
          after={shown.after}
          exposureBefore={shown.exposureBefore}
          exposure={shown.exposure}
          afterIsCurrent={shown.afterIsCurrent}
          onClose={closeResult}
        />
      )}
    </>
  )
  return { menu, dialogs }
}
