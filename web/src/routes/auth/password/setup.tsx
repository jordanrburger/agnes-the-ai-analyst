import { createFileRoute } from '@tanstack/react-router'
import { useState } from 'react'
import {
  PasswordSetupForm,
  type PasswordOutcomeMessage,
} from '../../../features/login/passwordForms'
import { termParams } from '../../../patterns/listState'
import { SignInBackLink, SignInPage } from '../../../patterns/SignInPage'
import { useSignInBrand } from '../../../features/login/api'
import { useValidatedSearch } from '../../../useValidatedSearch'

export const Route = createFileRoute('/auth/password/setup')({
  validateSearch: (raw: Record<string, unknown>) => termParams(raw, ['email', 'token']),
  component: PasswordSetupRoute,
})

const SIGN_IN = '/login/password'

function PasswordSetupRoute() {
  const { api } = Route.useRouteContext()
  const signIn = useSignInBrand(api)
  const { email = '', token = '' } = useValidatedSearch(Route)
  const [done, setDone] = useState<PasswordOutcomeMessage | null>(null)
  const brand = signIn.name
  const head = done
    ? { title: done.title, description: done.message }
    : email && token
      ? { title: 'Set up your account', description: `Choose a password to start using ${brand}.` }
      : {
          title: "This setup link can't be used",
          description:
            'It is missing its address or code. Open the link from your invitation email again, or ask your administrator for a new one.',
        }
  return (
    <SignInPage
      loading={signIn.pending}
      logoSvg={signIn.logoSvg}
      title={head.title}
      description={head.description}
      view={done ? 'done' : 'setup'}
    >
      {!done && email && token ? (
        <PasswordSetupForm api={api} brand={brand} email={email} token={token} onDone={setDone} />
      ) : null}
      <SignInBackLink href={SIGN_IN}>{done ? 'Sign in' : 'Back to sign in'}</SignInBackLink>
    </SignInPage>
  )
}
