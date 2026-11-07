import { createFileRoute } from '@tanstack/react-router'
import { useLoginOptions } from '../../features/login/api'
import { EmailLoginPage } from '../../features/login/EmailLoginPage'
import { validateLoginSearch } from '../../features/login/search'

export const Route = createFileRoute('/login/email')({
  validateSearch: (raw: Record<string, unknown>) => ({
    ...validateLoginSearch(raw),
    ...(raw.sent === '1' || raw.sent === 'true' || raw.sent === 1 || raw.sent === true ? { sent: true } : {}),
  }),
  component: EmailLoginRoute,
})

function EmailLoginRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const { next = '', sent = false } = Route.useSearch()
  const options = useLoginOptions(api, next, '')
  if (options.isPending) return null
  return (
    <EmailLoginPage
      api={api}
      instanceName={bootstrap.instance.name}
      next={options.data?.next ?? ''}
      allowedDomains={options.data?.allowed_domains ?? []}
      sent={sent}
    />
  )
}
