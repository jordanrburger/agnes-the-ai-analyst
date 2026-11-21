import { createFileRoute } from '@tanstack/react-router'
import { useSignInBrand } from '../../features/login/api'
import { LogoutForm } from '../../features/login/LogoutForm'
import { SignInPage } from '../../patterns/SignInPage'

export const Route = createFileRoute('/auth/logout')({
  component: LogoutRoute,
})

function LogoutRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const signIn = useSignInBrand(api)
  return (
    <SignInPage
      scene="away"
      loading={signIn.pending}
      logoSvg={signIn.logoSvg}
      title="Log out?"
      description={
        <>
          Sign out of {signIn.name} on this browser as <strong>{bootstrap.user.email ?? ''}</strong>
          .
        </>
      }
    >
      <LogoutForm csrfToken={bootstrap.csrf_token} />
    </SignInPage>
  )
}
