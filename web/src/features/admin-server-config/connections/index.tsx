// The Connections section of an area: rebuilt connections first, then classic-page links
// for anything not rebuilt yet.

import type { ApiClient } from '../../../api/client'
import { SectionCard } from '../../../patterns/SectionCard'
import type { ServerConfigApi, SettingsResponse } from '../api'
import { ClassicConnections } from '../model'
import { aiModules } from './ai'
import { chatModules } from './chat'
import { dataSourceModules } from './dataSources'
import { messagingModules } from './messaging'
import { operationsModules } from './operations'
import { ConnectionTestsProvider, type ConnectionModule } from './shared'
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

/** Card ids the new page renders itself, so the classic links for them are dropped. */
export const NATIVE_CARDS = MODULES.flatMap((m) => m.replaces)

export function AreaConnections({
  data,
  area,
  client,
  api,
}: {
  data: SettingsResponse
  area: string
  client: ServerConfigApi
  api: ApiClient
}) {
  const modules = MODULES.filter((m) => m.area === area)
  const classic = data.cards.some(
    (c) => c.area === area && c.group !== 'Not active' && !NATIVE_CARDS.includes(c.card_id),
  )
  if (!modules.length && !classic) return null
  return (
    <SectionCard id="connections" title="Connections" meta="Other services this area uses">
      <ConnectionTestsProvider client={client}>
        {modules.map((m, i) => (
          <div key={i} className="connection-group">
            {m.render({ data, client, api })}
          </div>
        ))}
      </ConnectionTestsProvider>
      {classic && <ClassicConnections data={data} area={area} skip={NATIVE_CARDS} />}
    </SectionCard>
  )
}
