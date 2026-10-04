import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useState } from 'react'
import type { DetailSection } from '../../../patterns'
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
  exposureBefore: ExposureView | null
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

function useContainmentData(purchase: PurchaseDetail) {
  const api = useWalletApi()
  const allowances = useQuery({
    queryKey: allowancesKeys.all,
    queryFn: () => allowancesApi(api).list(),
  })
  const merchants = useQuery({
    queryKey: merchantsKeys.all,
    queryFn: () => merchantsApi(api).list(),
  })
  const allowance = purchase.funding_user.deleted
    ? undefined
    : allowances.data?.find((a) => a.user.id === purchase.funding_user.id)
  const merchant = merchants.data?.find((m) => m.id === purchase.merchant?.id)
  return { allowance, merchant, ready: !allowances.isPending && !merchants.isPending }
}

function exposureTarget(control: Control, purchase: PurchaseDetail): [ExposureScope, string] {
  if (control === 'revoke_mandate') return ['mandate', purchase.mandate_id]
  if (control === 'block_merchant') return ['merchant', purchase.merchant?.id ?? '']
  return ['user', purchase.funding_user.id]
}

function PurchaseContainment({ purchase }: { purchase: PurchaseDetail }) {
  const api = useWalletApi()
  const queryClient = useQueryClient()
  const invalidateWallet = useInvalidateWallet()
  const { allowance, merchant, ready } = useContainmentData(purchase)
  const [control, setControl] = useState<Control | null>(null)
  const [shown, setShown] = useState<Shown | null>(null)
  const [scope, scopeId] = exposureTarget(control ?? 'revoke_mandate', purchase)
  const exposure = useQuery({
    queryKey: exposureKeys.get(scope, scopeId),
    queryFn: () => exposureApi(api).get(scope, scopeId),
    enabled: control !== null,
  })

  const run = useMutation({
    mutationFn: async ({
      kind,
      reason,
      exposureBefore,
    }: {
      kind: Control
      reason: string
      exposureBefore: ExposureView | null
    }): Promise<Shown> => {
      if (kind === 'revoke_mandate') {
        const r: MandateControlResult = await purchaseDetailApi(api).revokeMandate(
          purchase.mandate_id,
          reason,
        )
        return {
          title: 'Mandate revoked',
          before: mandateState(r.before),
          after: mandateState(r.after),
          exposureBefore,
          exposure: r.exposure,
          afterIsCurrent: true,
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
      const r = await allowancesApi(api).set(purchase.funding_user.id, {
        daily_usd: allowance.daily_usd,
        monthly_usd: allowance.monthly_usd,
        frozen: true,
        frozen_reason: reason,
      })
      return {
        title: 'Funding User frozen',
        before: allowanceState(r.before),
        after: allowanceState(r.after),
        exposureBefore,
        exposure: r.exposure,
        afterIsCurrent: true,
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

  const canRevoke = purchase.mandate?.status === 'active'
  const canBlock = merchant !== undefined && merchant.status !== 'blocked'
  const canFreeze = allowance !== undefined && !allowance.frozen
  const scopeLabel: Record<Control, string> = {
    revoke_mandate: `the Spending Mandate “${purchase.mandate?.task || purchase.mandate_id}”`,
    block_merchant: `the Merchant ${merchantName(purchase) ?? ''}`.trim(),
    freeze_person: `${personLabel(purchase.funding_user)}’s Spending Allowance`,
  }

  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      {ready && !canRevoke && !canBlock && !canFreeze && (
        <p>
          No containment action applies: the mandate, the Merchant and the allowance are already
          stopped or unknown.
        </p>
      )}
      <div className="tw:flex tw:flex-wrap tw:gap-2">
        {canRevoke && (
          <Button type="button" variant="danger" onClick={() => open('revoke_mandate')}>
            Revoke mandate
          </Button>
        )}
        {canBlock && (
          <Button type="button" variant="danger" onClick={() => open('block_merchant')}>
            Block merchant
          </Button>
        )}
        {canFreeze && (
          <Button type="button" variant="danger" onClick={() => open('freeze_person')}>
            Freeze Funding User
          </Button>
        )}
      </div>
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
          onConfirm={(reason) =>
            run.mutate({ kind: control, reason, exposureBefore: exposure.data ?? null })
          }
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
    </div>
  )
}

export function containmentSection(purchase: PurchaseDetail): DetailSection {
  return {
    id: 'containment',
    title: 'Stop further spending',
    meta: 'Payments already signed can still settle.',
    body: <PurchaseContainment purchase={purchase} />,
  }
}
