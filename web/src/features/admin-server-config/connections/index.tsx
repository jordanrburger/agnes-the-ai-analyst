import type { ApiClient } from '../../../api/client'
import { SectionCard } from '../../../patterns/SectionCard'
import type { ServerConfigApi, SettingsResponse } from '../api'
import { aiModules } from './ai'
import { chatModules } from './chat'
import { dataSourceModules } from './dataSources'
import { messagingModules } from './messaging'
import { operationsModules } from './operations'
import { ConnectionTestsProvider, EditProvider, type ConnectionModule } from './shared'
import { signOnModules } from './signOn'
import { storageMonitoringModules } from './storageMonitoring'

export const MODULES: ConnectionModule[] = [
  ...aiModules,
  ...chatModules,
  ...dataSourceModules,
  ...messagingModules,
  ...signOnModules,
  ...storageMonitoringModules,
  ...operationsModules,
]

export const NATIVE_CARDS = MODULES.flatMap((m) => m.replaces)

export function AreaConnections({
  data,
  area,
  client,
  api,
  canEdit = true,
}: {
  data: SettingsResponse
  area: string
  client: ServerConfigApi
  api: ApiClient
  canEdit?: boolean
}) {
  const modules = MODULES.filter((m) => m.area === area)
  if (!modules.length) return null
  return (
    <SectionCard id="connections" title="Connections" meta="Other services this area uses">
      <EditProvider value={canEdit}>
        <ConnectionTestsProvider client={client}>
          {modules.map((m, i) => (
            <div key={i} className="connection-group">
              {m.render({ data, client, api })}
            </div>
          ))}
        </ConnectionTestsProvider>
      </EditProvider>
    </SectionCard>
  )
}
