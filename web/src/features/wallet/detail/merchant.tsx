import { AppLink } from '../../../patterns/AppLink'
import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { ApiError } from '../../../api/errors'
import {
  FactList,
  SidePanel,
  type DetailSection,
  type OverflowMenuItem,
  type PageHeaderStatus,
  type FailedQuery,
  type QueryLike,
} from '../../../patterns'
import { exposureApi, exposureKeys } from '../api/exposure'
import {
  merchantsApi,
  merchantsKeys,
  type Merchant,
  type MerchantControlResult,
  type MerchantStatusBody,
} from '../api/merchants'
import { errorText } from '../format'
import { LimitsForm } from '../merchants/LimitsForm'
import { merchantActions, type MerchantAction } from '../merchants/MerchantMenu'
import { DONE, bodyFor } from '../merchants/MerchantsPanel'
import { ResetDialog } from '../merchants/ResetDialog'
import {
  STATUS_EXPLANATION,
  ceilingText,
  merchantControlState,
  merchantName,
  merchantStatus,
  safeOriginHref,
  statusText,
} from '../merchants/status'
import { validId } from '../purchases/search'
import { ControlResultDialog } from '../shell/ControlResultDialog'
import { networkLabel } from '../shell/network'
import { MUTED, walletStatus } from '../shell/StatusBadge'
import { useInvalidateWallet } from '../shell/WalletHeaderActions'
import { useWalletApi } from '../shell/useWalletOverview'
import { Address, AgentName, ContainmentDialog, PersonName, money, utcText } from '../ui'
import { RecordPurchases } from './RecordPurchases'

export const MERCHANT_NOT_FOUND = 'This merchant does not exist'

const NOT_FOUND = new ApiError(MERCHANT_NOT_FOUND, 404)

export function useMerchantRecord(merchantId: string): QueryLike<Merchant> & FailedQuery {
  const api = useWalletApi()
  const valid = validId(merchantId) !== undefined
  const merchants = useQuery({
    queryKey: merchantsKeys.all,
    queryFn: () => merchantsApi(api).list(),
    enabled: valid,
  })
  const refetch = merchants.refetch
  if (!valid) return { refetch, data: undefined, isPending: false, isError: true, error: NOT_FOUND }
  if (merchants.isPending)
    return { refetch, data: undefined, isPending: true, isError: false, error: null }
  if (merchants.isError)
    return { refetch, data: undefined, isPending: false, isError: true, error: merchants.error }
  const merchant = merchants.data.find((m) => m.id === merchantId)
  if (!merchant)
    return { refetch, data: undefined, isPending: false, isError: true, error: NOT_FOUND }
  return { refetch, data: merchant, isPending: false, isError: false, error: null }
}

export function Origin({ origin }: { origin: string }) {
  const href = safeOriginHref(origin)
  if (!href) return <span className="tw:break-all">{origin}</span>
  return (
    <AppLink className="tw:break-all" href={href} external>
      {origin}
    </AppLink>
  )
}

function LimitsBody({ merchant }: { merchant: Merchant }) {
  const status = merchantStatus(merchant)
  return (
    <div className="tw:flex tw:flex-col tw:items-start tw:gap-2">
      {status && <p className={MUTED}>{STATUS_EXPLANATION[status]}</p>}
      {status === 'promoted' && <p>{ceilingText(merchant)}</p>}
      {status === 'blocked' && (
        <p className="tw:whitespace-pre-wrap tw:break-words">
          {merchant.status_reason || 'No reason recorded'}
        </p>
      )}
      {status !== 'observed' && merchant.status_changed_by && (
        <span className={MUTED}>
          Changed by <PersonName person={merchant.status_changed_by} />
          {merchant.status_changed_at ? ` on ${utcText(merchant.status_changed_at)}` : ''}
        </span>
      )}
      <span className={MUTED}>
        {merchant.published_max_usd
          ? `Asks at most ${money(merchant.published_max_usd)} a purchase`
          : 'Has not published a maximum price'}
      </span>
    </div>
  )
}

interface Shown {
  title: string
  result: MerchantControlResult
}

const ACTION_LABEL: Record<MerchantAction, string> = {
  limits: 'Set merchant limits',
  standard: 'Back to standard limits',
  block: 'Block merchant',
  unblock: 'Unblock merchant',
}

export function merchantStatusBadge(merchant: Merchant): PageHeaderStatus {
  return walletStatus(merchantStatus(merchant) ?? 'observed', statusText(merchant))
}

export function useMerchantControls(merchant: Merchant | undefined, canControl: boolean) {
  const api = useWalletApi()
  const queryClient = useQueryClient()
  const invalidateWallet = useInvalidateWallet()
  const client = useMemo(() => merchantsApi(api), [api])
  const [acting, setActing] = useState<MerchantAction | null>(null)
  const [shown, setShown] = useState<Shown | null>(null)
  const merchantId = merchant?.id ?? ''
  const exposure = useQuery({
    queryKey: exposureKeys.get('merchant', merchantId),
    queryFn: () => exposureApi(api).get('merchant', merchantId),
    enabled: acting !== null && acting !== 'limits',
  })
  const update = useMutation({
    meta: { success: { inPlace: true }, errorShownInline: true },
    mutationFn: ({ body }: { action: MerchantAction; body: MerchantStatusBody }) =>
      client.setStatus(merchantId, body),
    onSuccess: (result, { action }) => {
      setShown({ title: DONE[action], result })
      setActing(null)
      return Promise.all([
        invalidateWallet(),
        queryClient.invalidateQueries({ queryKey: merchantsKeys.all }),
      ])
    },
  })
  const start = (action: MerchantAction) => {
    update.reset()
    setActing(action)
  }
  const cancel = () => {
    setActing(null)
    update.reset()
  }
  const name = merchant ? merchantName(merchant) : ''
  const updateError = update.isError ? errorText(update.error) : null
  const exposureError = exposure.isError ? errorText(exposure.error) : null
  const actions = merchant ? merchantActions(merchant, canControl) : []
  const secondaryAction = actions.includes('limits') ? (
    <Button
      type="button"
      variant="secondary"
      disabled={update.isPending}
      onClick={() => start('limits')}
    >
      {ACTION_LABEL.limits}
    </Button>
  ) : undefined
  const menu: OverflowMenuItem[] = actions
    .filter((action) => action !== 'limits')
    .map((action) => ({
      label: ACTION_LABEL[action],
      danger: action === 'block',
      pending: update.isPending,
      onSelect: () => start(action),
    }))
  const dialogs = merchant ? (
    <>
      <SidePanel
        open={acting === 'limits'}
        onOpenChange={(isOpen) => !isOpen && cancel()}
        title="Set merchant limits"
        subtitle={name}
      >
        {acting === 'limits' && (
          <LimitsForm
            merchant={merchant}
            busy={update.isPending}
            error={updateError}
            onSubmit={(body) => update.mutate({ action: 'limits', body })}
          />
        )}
      </SidePanel>
      {acting === 'block' && (
        <ContainmentDialog
          open
          control="block_merchant"
          scopeLabel={name}
          exposure={exposure.data}
          exposureError={exposureError}
          reasonRequired
          busy={update.isPending}
          error={updateError}
          onCancel={cancel}
          onConfirm={(reason) => update.mutate({ action: 'block', body: bodyFor('block', reason) })}
        />
      )}
      {(acting === 'unblock' || acting === 'standard') && (
        <ResetDialog
          kind={acting}
          name={name}
          exposure={exposure.data}
          exposureError={exposureError}
          busy={update.isPending}
          error={updateError}
          onCancel={cancel}
          onConfirm={(reason) => update.mutate({ action: acting, body: bodyFor(acting, reason) })}
        />
      )}
      {shown && (
        <ControlResultDialog
          title={shown.title}
          before={merchantControlState(shown.result.before)}
          after={merchantControlState(shown.result.after)}
          exposureBefore={shown.result.exposure_before}
          exposure={shown.result.exposure}
          afterIsCurrent={shown.result.after_is_current}
          onClose={() => setShown(null)}
        />
      )}
    </>
  ) : null
  return { secondaryAction, menu, dialogs }
}

export function merchantSections(merchant: Merchant): DetailSection[] {
  return [
    { id: 'limits', title: 'Merchant limits', body: <LimitsBody merchant={merchant} /> },
    {
      id: 'purchases',
      title: 'Purchases',
      body: <RecordPurchases by="merchant" id={merchant.id} />,
    },
  ]
}

export function merchantAside(merchant: Merchant): DetailSection[] {
  return [
    {
      id: 'facts',
      title: 'Merchant',
      body: (
        <FactList
          facts={[
            ...(merchant.display_name
              ? []
              : [{ label: 'Origin', value: <Origin origin={merchant.origin} /> }]),
            {
              label: 'Pays to',
              value: <Address value={merchant.pay_to} network={merchant.network} />,
            },
            { label: 'Network', value: networkLabel(merchant.network) },
            { label: 'First seen by', value: <AgentName agent={merchant.first_seen_agent} /> },
            { label: 'First seen', value: utcText(merchant.created_at) ?? 'Time not recorded' },
            {
              label: 'Purchases',
              value: `${merchant.purchase_count} (${merchant.settled_count} settled)`,
            },
            { label: 'Spent today', value: money(merchant.spent_today_usd) },
            { label: 'Spent this month', value: money(merchant.spent_month_usd) },
            { label: 'Pending', value: money(merchant.pending_usd) },
          ]}
        />
      ),
    },
  ]
}
