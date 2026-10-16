import { createFileRoute } from '@tanstack/react-router'
import { useLoginOptions } from '../../features/login/api'
import { LoginPage } from '../../features/login/LoginPage'
import { validateLoginSearch } from '../../features/login/search'

export const Route = createFileRoute('/login/')({
  validateSearch: validateLoginSearch,
  component: LoginRoute,
})

function LoginRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const { next = '', error = '' } = Route.useSearch()
  const options = useLoginOptions(api, next, error)
  if (options.isPending) return null
  const data = options.data
  return (
    <LoginPage
      instanceName={bootstrap.instance.name}
      operator={data?.operator ?? ''}
      logoSvg={data?.logo_svg ?? ''}
      hiddenFeatures={data?.hidden_features ?? []}
      providers={data?.providers ?? []}
      error={
        data ? data.error : 'Sign-in options could not be loaded. Reload the page to try again.'
      }
    />
  )
}
