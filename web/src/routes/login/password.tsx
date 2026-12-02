import { createFileRoute } from '@tanstack/react-router'
import { useState } from 'react'
import { signInName, usePasswordLoginOptions } from '../../features/login/api'
import {
  PasswordSignIn,
  passwordFootnote,
  passwordHead,
  passwordMode,
  passwordPageHref,
} from '../../features/login/PasswordSignIn'
import type { PasswordOutcomeMessage } from '../../features/login/passwordForms'
import { validateLoginSearch } from '../../features/login/search'
import { SignInBackLink, SignInPage } from '../../patterns/SignInPage'
import { useValidatedSearch } from '../../useValidatedSearch'

export const Route = createFileRoute('/login/password')({
  validateSearch: validateLoginSearch,
  component: PasswordLoginRoute,
})

function PasswordLoginRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const { next = '', error = '', tab } = useValidatedSearch(Route)
  const options = usePasswordLoginOptions(api, next, error)
  const mode = passwordMode(tab)
  const [requested, setRequested] = useState<PasswordOutcomeMessage | null>(null)
  const [requestedIn, setRequestedIn] = useState(mode)
  if (requestedIn !== mode) {
    setRequestedIn(mode)
    setRequested(null)
  }
  const target = options.data?.next ?? ''
  const head = requested
    ? { title: requested.title, description: requested.message }
    : passwordHead(mode, signInName(options.data))
  return (
    <SignInPage
      loading={options.isPending}
      logoSvg={options.data?.logo_svg ?? ''}
      view={requested ? 'requested' : mode}
      title={head.title}
      description={head.description}
      error={
        options.isError
          ? 'Sign-in options could not be loaded. Reload the page to try again.'
          : (options.data?.error ?? null)
      }
      footnote={requested ? null : passwordFootnote(mode, target)}
    >
      {requested ? (
        <SignInBackLink href={passwordPageHref(target, 'signin')}>Back to sign in</SignInBackLink>
      ) : (
        <PasswordSignIn
          api={api}
          mode={mode}
          next={target}
          csrfToken={bootstrap.csrf_token}
          googleUrl={options.data?.google_url ?? null}
          onRequested={setRequested}
        />
      )}
    </SignInPage>
  )
}
