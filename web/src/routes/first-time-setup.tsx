import { createFileRoute } from '@tanstack/react-router'
import { useMemo } from 'react'
import { FirstTimeSetupWizard } from '../features/first-time-setup/FirstTimeSetupWizard'
import { firstTimeSetupApi } from '../features/first-time-setup/api'

export const Route = createFileRoute('/first-time-setup')({
  component: FirstTimeSetupRoute,
})

function FirstTimeSetupRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => firstTimeSetupApi(api), [api])
  return <FirstTimeSetupWizard brand={bootstrap.instance.brand || 'Agnes'} client={client} />
}
