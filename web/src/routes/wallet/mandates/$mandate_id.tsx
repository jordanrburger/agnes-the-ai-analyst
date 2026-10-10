import { createFileRoute } from '@tanstack/react-router'
import { useEffect } from 'react'
import type { FinanceMandate } from '../../../features/wallet/api/mandates'
import {
  MANDATE_NOT_FOUND,
  mandateAside,
  mandateSections,
  mandateStatus,
  mandateTitle,
  useMandateControls,
  useMandateRecord,
} from '../../../features/wallet/detail/mandate'
import { useWalletShell } from '../../../features/wallet/shell/useWalletShell'
import { DetailPage, StateView } from '../../../patterns'

const TASK_LIMIT = 120

function shortTask(task: string): string {
  const line = task.replace(/\s+/g, ' ').trim()
  return line.length > TASK_LIMIT ? `${line.slice(0, TASK_LIMIT - 1)}…` : line
}

export const Route = createFileRoute('/wallet/mandates/$mandate_id')({
  component: WalletMandateRoute,
})

function WalletMandateRoute() {
  const { mandate_id } = Route.useParams()
  const { bootstrap } = Route.useRouteContext()
  const shell = useWalletShell('mandates')
  const canControl = shell.overview.data?.can_control === true
  const query = useMandateRecord(mandate_id)
  const controls = useMandateControls(query.data, canControl)

  useEffect(() => {
    if (query.data)
      document.title = `${mandateTitle(query.data)} — Agent Wallet — ${bootstrap.instance.name}`
  }, [query.data, bootstrap.instance.name])

  return (
    <DetailPage<FinanceMandate>
      query={query}
      header={(mandate) => ({
        eyebrow: 'Spending mandate',
        title: mandateTitle(mandate),
        subtitle: mandate.task ? shortTask(mandate.task) : undefined,
        status: mandateStatus(mandate),
        menu: controls.menu,
        back: { href: '/wallet/mandates', label: 'Mandates' },
      })}
      notes={() => shell.notice}
      sections={mandateSections}
      aside={mandateAside}
      loading={<StateView state="loading" message="Loading mandate…" />}
      failed={<StateView state="failed" message="Failed to load this mandate." />}
      notFound={<StateView state="not_found" message={MANDATE_NOT_FOUND} />}
    >
      {shell.toasts}
      {controls.dialogs}
    </DetailPage>
  )
}
