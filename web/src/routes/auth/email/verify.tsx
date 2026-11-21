import { createFileRoute } from '@tanstack/react-router'
import {
  RequestNewLinkButton,
  SignInWithLinkButton,
  useMagicLinkSignIn,
} from '../../../features/login/verifyLink'
import { searchString } from '../../../features/password/api'
import { SignInBackLink, SignInPage } from '../../../patterns/SignInPage'

export const Route = createFileRoute('/auth/email/verify')({
  component: EmailVerifyRoute,
})

function EmailVerifyRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const search = Route.useSearch()
  const email = searchString(search, 'email')
  const next = searchString(search, 'next')
  const nextQuery = next ? `?next=${encodeURIComponent(next)}` : ''
  const link = useMagicLinkSignIn(api, { email, token: searchString(search, 'token'), next })
  return (
    <SignInPage
      view={link.unusable ? 'unusable' : 'confirm'}
      title={
        link.unusable
          ? "This sign-in link can't be used"
          : `Sign in to ${bootstrap.instance.name || 'Agnes'}`
      }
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
      <SignInBackLink href={`/login${nextQuery}`}>Other ways to sign in</SignInBackLink>
    </SignInPage>
  )
}
