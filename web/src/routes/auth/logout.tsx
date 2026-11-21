import { createFileRoute } from '@tanstack/react-router'
import { LogoutForm } from '../../features/login/LogoutForm'
import { SignInPage } from '../../patterns/SignInPage'

export const Route = createFileRoute('/auth/logout')({
  component: LogoutRoute,
})

function LogoutRoute() {
  const { bootstrap } = Route.useRouteContext()
  return (
    <SignInPage
      title="Log out?"
      description={
        <>
          Sign out of {bootstrap.instance.name || 'Agnes'} on this browser as{' '}
          <strong>{bootstrap.user.email ?? ''}</strong>.
        </>
      }
    >
      <LogoutForm csrfToken={bootstrap.csrf_token} />
    </SignInPage>
  )
}
