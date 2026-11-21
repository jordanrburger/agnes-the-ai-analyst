import { createFileRoute } from '@tanstack/react-router'
import { usePasswordLoginOptions } from '../../features/login/api'
import {
  PasswordSignIn,
  passwordFootnote,
  passwordHead,
  passwordMode,
} from '../../features/login/PasswordSignIn'
import { validateLoginSearch } from '../../features/login/search'
import { SignInPage } from '../../patterns/SignInPage'

export const Route = createFileRoute('/login/password')({
  validateSearch: validateLoginSearch,
  component: PasswordLoginRoute,
})

function PasswordLoginRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const { next = '', error = '', tab } = Route.useSearch()
  const options = usePasswordLoginOptions(api, next, error)
  const mode = passwordMode(tab)
  const head = passwordHead(mode, bootstrap.instance.name || 'Agnes')
  return (
    <SignInPage
      loading={options.isPending}
      title={head.title}
      description={head.description}
      error={
        options.isError
          ? 'Sign-in options could not be loaded. Reload the page to try again.'
          : (options.data?.error ?? null)
      }
      footnote={passwordFootnote(mode)}
    >
      <PasswordSignIn
        mode={mode}
        next={options.data?.next ?? ''}
        csrfToken={bootstrap.csrf_token}
        googleUrl={options.data?.google_url ?? null}
      />
    </SignInPage>
  )
}
