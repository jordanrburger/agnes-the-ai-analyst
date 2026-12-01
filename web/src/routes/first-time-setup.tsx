import { createFileRoute } from '@tanstack/react-router'
import { useCallback, useMemo } from 'react'
import { createApiClient } from '../api/client'
import { registerClient } from '../features/admin-tables/registerApi'
import { FirstTimeSetupWizard } from '../features/first-time-setup/FirstTimeSetupWizard'
import { firstTimeSetupApi } from '../features/first-time-setup/api'
import { brandNames } from '../brand'

export const Route = createFileRoute('/first-time-setup')({
  component: FirstTimeSetupRoute,
})

function FirstTimeSetupRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => firstTimeSetupApi(api), [api])
  const tablesClient = useCallback(
    (token: string) =>
      registerClient(
        createApiClient(bootstrap.csrf_token, '', { Authorization: `Bearer ${token}` }),
      ),
    [bootstrap.csrf_token],
  )
  return (
    <FirstTimeSetupWizard
      brand={brandNames(bootstrap.instance).full}
      client={client}
      tablesClient={tablesClient}
    />
  )
}
