import { createFileRoute } from '@tanstack/react-router'
import { LogoutPage } from '../../features/login/LogoutPage'

export const Route = createFileRoute('/auth/logout')({
  component: LogoutRoute,
})

function LogoutRoute() {
  const { bootstrap } = Route.useRouteContext()
  return (
    <LogoutPage
      brand={bootstrap.instance.brand}
      email={bootstrap.user.email ?? ''}
      csrfToken={bootstrap.csrf_token}
    />
  )
}
