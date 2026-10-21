import { createFileRoute } from '@tanstack/react-router'
import { useLoginOptions } from '../../features/login/api'
import { PasswordLoginPage } from '../../features/login/PasswordLoginPage'
import { validateLoginSearch } from '../../features/login/search'

export const Route = createFileRoute('/login/password')({
  validateSearch: validateLoginSearch,
  component: PasswordLoginRoute,
})

function PasswordLoginRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const { next = '', error = '' } = Route.useSearch()
  const options = useLoginOptions(api, next, error)
  if (options.isPending) return null
  return (
    <PasswordLoginPage
      instanceName={bootstrap.instance.name}
      next={options.data?.next ?? ''}
      googleUrl={options.data?.google_url ?? null}
      error={error ? (options.data?.error ?? null) : null}
    />
  )
}
