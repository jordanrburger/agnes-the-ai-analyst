import { createFileRoute } from '@tanstack/react-router'
import { useLoginOptions } from '../../features/login/api'
import { useGreeting } from '../../features/login/greeting'
import { ProviderButtons } from '../../features/login/ProviderButtons'
import { validateLoginSearch } from '../../features/login/search'
import { SignInPage } from '../../patterns/SignInPage'

export const Route = createFileRoute('/login/')({
  validateSearch: validateLoginSearch,
  component: LoginRoute,
})

function LoginRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const { next = '', error = '' } = Route.useSearch()
  const options = useLoginOptions(api, next, error)
  const greeting = useGreeting()
  const data = options.data
  const brand = bootstrap.instance.name || 'Agnes'
  const providers = data?.providers ?? []
  return (
    <SignInPage
      loading={options.isPending}
      logoSvg={data?.logo_svg ?? ''}
      title={greeting}
      description={`Sign in to continue to ${brand}.`}
      note={data?.operator ? `Operated by ${data.operator}` : undefined}
      error={
        data ? data.error : 'Sign-in options could not be loaded. Reload the page to try again.'
      }
      footnote={providers.length ? `Need access? Ask your ${brand} administrator.` : undefined}
    >
      <ProviderButtons providers={providers} />
    </SignInPage>
  )
}
