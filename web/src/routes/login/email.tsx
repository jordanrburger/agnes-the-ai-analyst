import { createFileRoute } from '@tanstack/react-router'
import { useLoginOptions } from '../../features/login/api'
import { EmailLoginPage } from '../../features/login/EmailLoginPage'
import { validateLoginSearch } from '../../features/login/search'

export const Route = createFileRoute('/login/email')({
  validateSearch: validateLoginSearch,
  component: EmailLoginRoute,
})

function EmailLoginRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const { next = '' } = Route.useSearch()
  const options = useLoginOptions(api, next, '')
  if (options.isPending) return null
  return (
    <EmailLoginPage
      instanceName={bootstrap.instance.name}
      next={options.data?.next ?? ''}
      allowedDomains={options.data?.allowed_domains ?? []}
    />
  )
}
