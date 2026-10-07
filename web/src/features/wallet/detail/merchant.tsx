import { Badge, Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { ApiError } from '../../../api/errors'
import { FactList, SidePanel, type DetailSection, type QueryLike } from '../../../patterns'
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
import {
  MERCHANT_ACTION_LABEL,
  merchantActions,
  type MerchantAction,
} from '../merchants/MerchantMenu'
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
import { MUTED } from '../shell/StatusBadge'
import { useInvalidateWallet } from '../shell/WalletHeaderActions'
import { useWalletApi } from '../shell/useWalletOverview'
import { Address, AgentName, ContainmentDialog, PersonName, money, utcText } from '../ui'
import { RecordPurchases } from './RecordPurchases'

export const MERCHANT_NOT_FOUND = 'This merchant does not exist'

const NOT_FOUND = new ApiError(MERCHANT_NOT_FOUND, 404)

const STATUS_COLOR = {
  observed: 'gray-inverse',
  promoted: 'green-inverse',
  blocked: 'red',
} as const

export function useMerchantRecord(merchantId: string): QueryLike<Merchant> {
  const api = useWalletApi()
  const valid = validId(merchantId) !== undefined
  const merchants = useQuery({
    queryKey: merchantsKeys.all,
    queryFn: () => merchantsApi(api).list(),
    enabled: valid,
  })
  if (!valid) return { data: undefined, isPending: false, isError: true, error: NOT_FOUND }
  if (merchants.isPending) return { data: undefined, isPending: true, isError: false, error: null }
  if (merchants.isError)
    return { data: undefined, isPending: false, isError: true, error: merchants.error }
  const merchant = merchants.data.find((m) => m.id === merchantId)
  if (!merchant) return { data: undefined, isPending: false, isError: true, error: NOT_FOUND }
  return { data: merchant, isPending: false, isError: false, error: null }
}

function Origin({ origin }: { origin: string }) {
  const href = safeOriginHref(origin)
  if (!href) return <span className="tw:break-all">{origin}</span>
  return (
    <a className="tw:break-all" href={href} target="_blank" rel="noopener noreferrer">
      {origin}
      <span className="tw:sr-only"> (opens in a new tab)</span>
    </a>
  )
}

function LimitsBody({ merchant }: { merchant: Merchant }) {
  const status = merchantStatus(merchant)
  return (
    <div className="tw:flex tw:flex-col tw:items-start tw:gap-2">
      <Badge color={status ? STATUS_COLOR[status] : 'gray-inverse'}>{statusText(merchant)}</Badge>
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

function MerchantControls({ merchant }: { merchant: Merchant }) {
  const api = useWalletApi()
  const queryClient = useQueryClient()
  const invalidateWallet = useInvalidateWallet()
  const client = useMemo(() => merchantsApi(api), [api])
  const [acting, setActing] = useState<MerchantAction | null>(null)
  const [shown, setShown] = useState<Shown | null>(null)
  const exposure = useQuery({
    queryKey: exposureKeys.get('merchant', merchant.id),
    queryFn: () => exposureApi(api).get('merchant', merchant.id),
    enabled: acting !== null && acting !== 'limits',
  })
  const update = useMutation({
    mutationFn: ({ body }: { action: MerchantAction; body: MerchantStatusBody }) =>
      client.setStatus(merchant.id, body),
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
  const name = merchantName(merchant)
  const updateError = update.isError ? errorText(update.error) : null
  const exposureError = exposure.isError ? errorText(exposure.error) : null
  return (
    <>
      <div className="tw:flex tw:flex-wrap tw:gap-2">
        {merchantActions(merchant, true).map((action) => (
          <Button
            key={action}
            type="button"
            size="small"
            variant={action === 'block' ? 'danger' : 'outline'}
            disabled={update.isPending}
            onClick={() => start(action)}
          >
            {MERCHANT_ACTION_LABEL[action]}
          </Button>
        ))}
      </div>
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
  )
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

export function merchantAside(canControl: boolean) {
  return (merchant: Merchant): DetailSection[] => {
    const sections: DetailSection[] = [
      {
        id: 'facts',
        title: 'Merchant',
        body: (
          <FactList
            facts={[
              { label: 'Origin', value: <Origin origin={merchant.origin} /> },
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
    if (canControl)
      sections.push({
        id: 'controls',
        title: 'Containment',
        body: <MerchantControls merchant={merchant} />,
      })
    return sections
  }
}
