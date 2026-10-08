import { createFileRoute } from '@tanstack/react-router'
import { useEffect } from 'react'
import {
  MERCHANT_NOT_FOUND,
  merchantAside,
  merchantSections,
  useMerchantRecord,
} from '../../../features/wallet/detail/merchant'
import type { Merchant } from '../../../features/wallet/api/merchants'
import { merchantName } from '../../../features/wallet/merchants/status'
import { useWalletShell } from '../../../features/wallet/shell/useWalletShell'
import { DetailPage, StateView } from '../../../patterns'

export const Route = createFileRoute('/wallet/merchants/$merchant_id')({
  component: WalletMerchantRoute,
})

function WalletMerchantRoute() {
  const { merchant_id } = Route.useParams()
  const { bootstrap } = Route.useRouteContext()
  const shell = useWalletShell('merchants')
  const canControl = shell.overview.data?.can_control === true
  const query = useMerchantRecord(merchant_id)

  useEffect(() => {
    if (query.data)
      document.title = `${merchantName(query.data)} — Agent Wallet — ${bootstrap.instance.name}`
  }, [query.data, bootstrap.instance.name])

  return (
    <DetailPage<Merchant>
      query={query}
      header={(merchant) => ({
        ...shell.header,
        eyebrow: 'Merchant',
        title: merchantName(merchant),
        back: { href: '/wallet/merchants', label: 'Merchants' },
      })}
      notes={() => shell.notice}
      sections={merchantSections}
      aside={merchantAside(canControl)}
      loading={<StateView state="loading" message="Loading merchant…" />}
      failed={<StateView state="failed" message="Failed to load this merchant." />}
      notFound={<StateView state="not_found" message={MERCHANT_NOT_FOUND} />}
    >
      {shell.toasts}
    </DetailPage>
  )
}
