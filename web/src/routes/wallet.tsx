import { useQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useMemo, useState } from 'react'
import { ToastStack, useToasts } from '../components/Toaster'
import { IndexPage } from '../patterns'
import { WALLET_KEYS, walletApi } from '../features/wallet/api'
import { HaltedNotice } from '../features/wallet/OverviewPanel'
import type { WalletTab } from '../features/wallet/types'
import { WalletPanel, WalletTabs } from '../features/wallet/WalletTabs'

export const Route = createFileRoute('/wallet')({
  component: WalletRoute,
})

function WalletRoute() {
  const { api } = Route.useRouteContext()
  const client = useMemo(() => walletApi(api), [api])
  const { toasts, toast } = useToasts()
  const [tab, setTab] = useState<WalletTab>('overview')
  const overview = useQuery({ queryKey: WALLET_KEYS.overview, queryFn: client.overview })

  return (
    <IndexPage
      header={{
        eyebrow: 'Finance',
        title: 'Agent Wallet',
        subtitle:
          'Balance, purchases, merchants and spending allowances of the wallet your agents pay from.',
      }}
      tabs={<WalletTabs value={tab} onChange={setTab} />}
      notice={<HaltedNotice client={client} overview={overview.data} toast={toast} />}
      sections={
        <WalletPanel
          tab={tab}
          client={client}
          overview={{
            data: overview.data,
            isPending: overview.isPending,
            isError: overview.isError,
            error: overview.error,
          }}
          toast={toast}
        />
      }
    >
      <ToastStack toasts={toasts} />
    </IndexPage>
  )
}
