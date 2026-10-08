import { createFileRoute } from '@tanstack/react-router'
import { useEffect } from 'react'
import type { FinanceMandate } from '../../../features/wallet/api/mandates'
import {
  MANDATE_NOT_FOUND,
  mandateAside,
  mandateSections,
  mandateTitle,
  useMandateRecord,
} from '../../../features/wallet/detail/mandate'
import { useWalletShell } from '../../../features/wallet/shell/useWalletShell'
import { DetailPage, StateView } from '../../../patterns'

export const Route = createFileRoute('/wallet/mandates/$mandate_id')({
  component: WalletMandateRoute,
})

function WalletMandateRoute() {
  const { mandate_id } = Route.useParams()
  const { bootstrap } = Route.useRouteContext()
  const shell = useWalletShell('mandates')
  const canControl = shell.overview.data?.can_control === true
  const query = useMandateRecord(mandate_id)

  useEffect(() => {
    if (query.data)
      document.title = `${mandateTitle(query.data)} — Agent Wallet — ${bootstrap.instance.name}`
  }, [query.data, bootstrap.instance.name])

  return (
    <DetailPage<FinanceMandate>
      query={query}
      header={(mandate) => ({
        ...shell.header,
        eyebrow: 'Spending Mandate',
        title: mandateTitle(mandate),
        back: { href: '/wallet/mandates', label: 'Mandates' },
      })}
      notes={() => shell.notice}
      sections={mandateSections}
      aside={mandateAside(canControl)}
      loading={<StateView state="loading" message="Loading mandate…" />}
      failed={<StateView state="failed" message="Failed to load this mandate." />}
      notFound={<StateView state="not_found" message={MANDATE_NOT_FOUND} />}
    >
      {shell.toasts}
    </DetailPage>
  )
}
