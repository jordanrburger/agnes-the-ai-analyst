import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useState } from 'react'
import { IndexSection, SidePanel } from '../../../patterns'
import { exposureApi, exposureKeys } from '../api/exposure'
import {
  merchantsKeys,
  type Merchant,
  type MerchantControlResult,
  type MerchantStatusBody,
  type MerchantsApi,
} from '../api/merchants'
import { errorText } from '../format'
import { ControlResultDialog } from '../shell/ControlResultDialog'
import { MUTED } from '../shell/StatusBadge'
import { useInvalidateWallet } from '../shell/WalletHeaderActions'
import { useWalletApi } from '../shell/useWalletOverview'
import { ContainmentDialog, MERCHANT_STATUS_TEXT } from '../ui'
import { MERCHANT_COLUMNS } from './columns'
import { LimitsForm } from './LimitsForm'
import { MerchantMenu, type MerchantAction } from './MerchantMenu'
import { ResetDialog } from './ResetDialog'
import { MERCHANT_STATUSES, isFiltered, type MerchantSearch } from './search'
import {
  STATUS_EXPLANATION,
  merchantControlState,
  merchantName,
  merchantSearchText,
} from './status'

interface Acting {
  merchant: Merchant
  action: MerchantAction
}

interface Shown {
  title: string
  result: MerchantControlResult
}

export const DONE: Record<MerchantAction, string> = {
  limits: 'Merchant limits set',
  block: 'Merchant blocked',
  unblock: 'Merchant unblocked',
  standard: 'Merchant back to standard limits',
}

export function bodyFor(action: MerchantAction, reason: string): MerchantStatusBody {
  if (action === 'block') return { status: 'blocked', reason }
  return reason ? { status: 'observed', reason } : { status: 'observed' }
}

function StatusLegend() {
  return (
    <section aria-label="What the merchant limits mean" className="tw:flex tw:flex-col tw:gap-1">
      <dl
        className="tw:m-0 tw:grid tw:gap-x-4 tw:gap-y-1 tw:text-sm"
        style={{ gridTemplateColumns: 'max-content 1fr' }}
      >
        {MERCHANT_STATUSES.map((status) => (
          <div key={status} className="tw:contents">
            <dt className="tw:font-semibold">{MERCHANT_STATUS_TEXT[status]}</dt>
            <dd className={`${MUTED} tw:m-0`}>{STATUS_EXPLANATION[status]}</dd>
          </div>
        ))}
      </dl>
    </section>
  )
}

export interface MerchantsPanelProps {
  client: MerchantsApi
  canControl: boolean
  search: MerchantSearch
  onSearch: (search: MerchantSearch) => void
}

export function MerchantsPanel({ client, canControl, search, onSearch }: MerchantsPanelProps) {
  const api = useWalletApi()
  const queryClient = useQueryClient()
  const invalidateWallet = useInvalidateWallet()
  const [acting, setActing] = useState<Acting | null>(null)
  const [shown, setShown] = useState<Shown | null>(null)
  const merchants = useQuery({ queryKey: merchantsKeys.all, queryFn: client.list })
  const needsExposure = acting !== null && acting.action !== 'limits'
  const exposureId = acting?.merchant.id ?? ''
  const exposure = useQuery({
    queryKey: exposureKeys.get('merchant', exposureId),
    queryFn: () => exposureApi(api).get('merchant', exposureId),
    enabled: needsExposure,
  })

  const update = useMutation({
    meta: { success: { inPlace: true }, errorShownInline: true },
    mutationFn: ({ merchant, body }: { merchant: Merchant; body: MerchantStatusBody }) =>
      client.setStatus(merchant.id, body),
    onSuccess: (result) => {
      if (acting) setShown({ title: DONE[acting.action], result })
      setActing(null)
      return Promise.all([
        invalidateWallet(),
        queryClient.invalidateQueries({ queryKey: merchantsKeys.all }),
      ])
    },
  })

  const start = (merchant: Merchant, action: MerchantAction) => {
    update.reset()
    setActing({ merchant, action })
  }
  const cancel = useCallback(() => {
    setActing(null)
    update.reset()
  }, [update])
  const closeResult = useCallback(() => setShown(null), [])

  const status = search.status
  const rows = merchants.data?.filter((m) => !status || m.status === status)
  const updateError = update.isError ? errorText(update.error) : null
  const exposureError = exposure.isError ? errorText(exposure.error) : null
  const setStatus = (next: MerchantSearch['status']) => onSearch({ ...search, status: next })

  return (
    <>
      <StatusLegend />
      <div
        role="group"
        aria-label="Show merchants with"
        className="tw:flex tw:flex-wrap tw:items-center tw:gap-2"
      >
        <Button
          type="button"
          size="small"
          variant={status ? 'secondary' : 'primary'}
          aria-pressed={!status}
          onClick={() => setStatus(undefined)}
        >
          All
        </Button>
        {MERCHANT_STATUSES.map((s) => (
          <Button
            key={s}
            type="button"
            size="small"
            variant={status === s ? 'primary' : 'secondary'}
            aria-pressed={status === s}
            onClick={() => setStatus(s)}
          >
            {MERCHANT_STATUS_TEXT[s]}
          </Button>
        ))}
        {isFiltered(search) && (
          <Button type="button" size="small" variant="secondary" onClick={() => onSearch({})}>
            Clear filters
          </Button>
        )}
      </div>
      <IndexSection
        title="Merchants"
        query={{
          data: rows,
          isPending: merchants.isPending,
          isError: merchants.isError,
          error: merchants.error,
        }}
        search={{
          label: 'Search merchants',
          placeholder: 'Search by name or address…',
          value: search.q ?? '',
          onChange: (q) => onSearch({ ...search, q: q === '' ? undefined : q }),
          searchText: merchantSearchText,
        }}
        count={{ noun: 'merchant' }}
        body={{
          columns: MERCHANT_COLUMNS,
          rowKey: (m) => m.id,
          pinnedActions: true,
          rowActions: (m) => (
            <MerchantMenu
              merchant={m}
              canControl={canControl}
              pending={update.isPending}
              onAction={(action) => start(m, action)}
            />
          ),
          messages: {
            loading: 'Loading merchants…',
            empty: status
              ? `No merchant has ${MERCHANT_STATUS_TEXT[status]}.`
              : 'No agent has paid or seen a merchant yet.',
            nothingFound: `No merchants match “${search.q ?? ''}”`,
            failed: merchants.error
              ? 'Failed to load merchants: ' + errorText(merchants.error)
              : undefined,
          },
        }}
      />
      {canControl && (
        <SidePanel
          open={acting?.action === 'limits'}
          onOpenChange={(isOpen) => !isOpen && cancel()}
          title="Set merchant limits"
          subtitle={acting ? merchantName(acting.merchant) : undefined}
        >
          {acting?.action === 'limits' && (
            <LimitsForm
              key={acting.merchant.id}
              merchant={acting.merchant}
              busy={update.isPending}
              error={updateError}
              onSubmit={(body) => update.mutate({ merchant: acting.merchant, body })}
            />
          )}
        </SidePanel>
      )}
      {acting?.action === 'block' && (
        <ContainmentDialog
          open
          control="block_merchant"
          scopeLabel={merchantName(acting.merchant)}
          exposure={exposure.data}
          exposureError={exposureError}
          reasonRequired
          busy={update.isPending}
          error={updateError}
          onCancel={cancel}
          onConfirm={(reason) =>
            update.mutate({ merchant: acting.merchant, body: bodyFor('block', reason) })
          }
        />
      )}
      {(acting?.action === 'unblock' || acting?.action === 'standard') && (
        <ResetDialog
          kind={acting.action}
          name={merchantName(acting.merchant)}
          exposure={exposure.data}
          exposureError={exposureError}
          busy={update.isPending}
          error={updateError}
          onCancel={cancel}
          onConfirm={(reason) =>
            update.mutate({ merchant: acting.merchant, body: bodyFor(acting.action, reason) })
          }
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
          onClose={closeResult}
        />
      )}
    </>
  )
}
