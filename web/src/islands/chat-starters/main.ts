import '../../randomUuidPolyfill'
import { createApiClient } from '../../api/client'
import { homeDashboardApi, type HomePin } from '../../features/dashboard/api'
import { agentResults } from '../../features/dashboard/model'
import { pickStarters, recentChats } from '../../features/dashboard/starters'

export const CHAT_STARTERS_EVENT = 'agnes:chat-starters'

declare global {
  interface Window {
    agnesChatStarters?: { id: string; label: string; reason?: string }[]
  }
}

async function livePins(client: ReturnType<typeof homeDashboardApi>): Promise<HomePin[]> {
  const list = await client.pins().catch(() => null)
  const pins = list?.pins ?? []
  return Promise.all(
    pins.map(async (pin) =>
      pin.available
        ? {
            ...pin,
            last_value: await client
              .tileData(pin.artifact_id, pin.query_name)
              .catch(() => pin.last_value),
          }
        : pin,
    ),
  )
}

export async function chatStarters(
  client = homeDashboardApi(createApiClient('')),
  withPins = document.body.dataset.pinHome === '1',
) {
  const [pins, schedules, chats, generic] = await Promise.all([
    withPins ? livePins(client) : [],
    client.schedules().catch(() => null),
    recentChats().catch(() => []),
    client.suggestions().catch(() => []),
  ])
  return pickStarters({ pins, results: agentResults(schedules), chats, generic }).map((item) => ({
    id: item.id,
    label: item.label,
    reason: item.reason,
  }))
}

if (document.getElementById('rdb-actions')) {
  void chatStarters().then((items) => {
    window.agnesChatStarters = items
    document.dispatchEvent(new CustomEvent(CHAT_STARTERS_EVENT, { detail: { items } }))
  })
}
