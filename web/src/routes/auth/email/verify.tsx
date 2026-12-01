import { createFileRoute } from '@tanstack/react-router'
import {
  RequestNewLinkButton,
  SignInWithLinkButton,
  useMagicLinkSignIn,
} from '../../../features/login/verifyLink'
import { searchString } from '../../../features/password/api'
import { SignInBackLink, SignInPage } from '../../../patterns/SignInPage'
import { useSignInBrand } from '../../../features/login/api'
import { useValidatedSearch } from '../../../useValidatedSearch'

export const Route = createFileRoute('/auth/email/verify')({
  component: EmailVerifyRoute,
})

function EmailVerifyRoute() {
  const { api } = Route.useRouteContext()
  const signIn = useSignInBrand(api)
  const search = useValidatedSearch(Route)
  const email = searchString(search, 'email')
  const next = searchString(search, 'next')
  const nextQuery = next ? `?next=${encodeURIComponent(next)}` : ''
  const link = useMagicLinkSignIn(api, { email, token: searchString(search, 'token'), next })
  return (
    <SignInPage
      loading={signIn.pending}
      logoSvg={signIn.logoSvg}
      view={link.unusable ? 'unusable' : 'confirm'}
      title={link.unusable ? "This sign-in link can't be used" : `Sign in to ${signIn.name}`}
      description={
        link.unusable ? (
          'It has expired or was already used. Request a new link to sign in.'
        ) : (
          <>
            You are signing in as <strong>{email}</strong>. Continue only if you asked for this
            link.
          </>
        )
      }
      error={link.error}
    >
      {link.unusable ? (
        <RequestNewLinkButton href={`/login/email${nextQuery}`} />
      ) : (
        <SignInWithLinkButton busy={link.busy} onClick={link.signIn} />
      )}
      {signIn.otherWays ? (
        <SignInBackLink href={`/login${nextQuery}`}>Other ways to sign in</SignInBackLink>
      ) : null}
    </SignInPage>
  )
}
