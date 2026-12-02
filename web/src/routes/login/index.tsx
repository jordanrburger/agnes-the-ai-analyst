import { createFileRoute, useNavigate } from '@tanstack/react-router'
import { useEffect } from 'react'
import { signInName, useLoginOptions } from '../../features/login/api'
import { useGreeting } from '../../features/login/greeting'
import { ProviderButtons } from '../../features/login/ProviderButtons'
import { validateLoginSearch } from '../../features/login/search'
import { SignInPage } from '../../patterns/SignInPage'
import { useValidatedSearch } from '../../useValidatedSearch'

export const Route = createFileRoute('/login/')({
  validateSearch: validateLoginSearch,
  component: LoginRoute,
})

function LoginRoute() {
  const { api } = Route.useRouteContext()
  const { next = '', error = '' } = useValidatedSearch(Route)
  const options = useLoginOptions(api, next, error)
  const greeting = useGreeting()
  const navigate = useNavigate()
  const data = options.data
  const brand = signInName(data)
  const providers = data?.providers ?? []
  const only = providers.length === 1 ? providers[0]!.name : null
  const single = only === 'password' || only === 'email'
  useEffect(() => {
    if (!single) return
    void navigate({
      to: only === 'password' ? '/login/password' : '/login/email',
      search: { ...(next ? { next } : {}), ...(error ? { error } : {}) },
      replace: true,
    })
  }, [single, only, next, error, navigate])
  return (
    <SignInPage
      loading={options.isPending || single}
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
