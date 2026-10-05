import { createFileRoute } from '@tanstack/react-router'
import { useEffect } from 'react'
import {
  PERSON_NOT_FOUND,
  personAside,
  personSections,
  usePersonRecord,
  type PersonRecord,
} from '../../../features/wallet/detail/person'
import { useWalletShell } from '../../../features/wallet/shell/useWalletShell'
import { personLabel } from '../../../features/wallet/ui'
import { DetailPage, StateView } from '../../../patterns'

export const Route = createFileRoute('/wallet/allowances/$user_id')({
  component: WalletPersonRoute,
})

function WalletPersonRoute() {
  const { user_id } = Route.useParams()
  const { bootstrap } = Route.useRouteContext()
  const shell = useWalletShell('allowances')
  const canControl = shell.overview.data?.can_control === true
  const query = usePersonRecord(user_id)

  useEffect(() => {
    if (query.data)
      document.title = `${personLabel(query.data.person)} — Agent Wallet — ${bootstrap.instance.name}`
  }, [query.data, bootstrap.instance.name])

  return (
    <DetailPage<PersonRecord>
      query={query}
      header={(record) => ({
        ...shell.header,
        eyebrow: record.funding ? 'Funding User' : 'Person',
        title: personLabel(record.person),
        back: { href: '/wallet/allowances', label: 'Spending Allowances' },
      })}
      notes={() => shell.notice}
      sections={personSections(user_id)}
      aside={personAside(canControl)}
      loading={<StateView state="loading" message="Loading person…" />}
      failed={<StateView state="failed" message="Failed to load this person." />}
      notFound={<StateView state="not_found" message={PERSON_NOT_FOUND} />}
    >
      {shell.toasts}
    </DetailPage>
  )
}
