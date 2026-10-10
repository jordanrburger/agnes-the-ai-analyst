import { createFileRoute } from '@tanstack/react-router'
import { PrivacyPage } from '../features/privacy/PrivacyPage'

export const Route = createFileRoute('/privacy')({
  component: PrivacyRoute,
})

function PrivacyRoute() {
  const { bootstrap } = Route.useRouteContext()
  return <PrivacyPage instance={bootstrap.instance} />
}
