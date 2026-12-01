import { createFileRoute } from '@tanstack/react-router'
import { useState } from 'react'
import {
  NewPasswordForm,
  ResetRequestForm,
  type PasswordOutcomeMessage,
} from '../../../features/login/passwordForms'
import { searchString } from '../../../features/password/api'
import { SignInBackLink, SignInPage } from '../../../patterns/SignInPage'
import { useSignInBrand } from '../../../features/login/api'
import { useValidatedSearch } from '../../../useValidatedSearch'

export const Route = createFileRoute('/auth/password/reset')({
  component: PasswordResetRoute,
})

const BACK = '/login/password'

function PasswordResetRoute() {
  const { api } = Route.useRouteContext()
  const signIn = useSignInBrand(api)
  const search = useValidatedSearch(Route)
  const [done, setDone] = useState<PasswordOutcomeMessage | null>(null)
  const email = searchString(search, 'email')
  const token = searchString(search, 'token')
  const forced = searchString(search, 'reason') === 'must_change'
  const withLink = Boolean(email && token)
  const head = done
    ? { title: done.title, description: done.message }
    : withLink
      ? forced
        ? {
            title: 'Choose your password',
            description:
              'You signed in with a one-time password that was set for you. Choose your own to finish signing in.',
          }
        : {
            title: 'Choose a new password',
            description: "Pick a password you don't use anywhere else.",
          }
      : {
          title: 'Reset your password',
          description: "Enter your email and we'll send you a link to choose a new password.",
        }
  return (
    <SignInPage
      loading={signIn.pending}
      logoSvg={signIn.logoSvg}
      title={head.title}
      description={head.description}
      view={done ? 'done' : withLink ? 'choose' : 'request'}
    >
      {done ? null : withLink ? (
        <NewPasswordForm
          api={api}
          email={email}
          token={token}
          next={searchString(search, 'next')}
          onDone={setDone}
        />
      ) : (
        <ResetRequestForm api={api} email={email} onDone={setDone} />
      )}
      <SignInBackLink href={BACK}>Back to sign in</SignInBackLink>
    </SignInPage>
  )
}
