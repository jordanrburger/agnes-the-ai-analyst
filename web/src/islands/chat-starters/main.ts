import { createApiClient } from '../../api/client'
import { homeDashboardApi } from '../../features/dashboard/api'
import { agentResults } from '../../features/dashboard/model'
import { pickStarters, recentChats } from '../../features/dashboard/starters'

export const CHAT_STARTERS_EVENT = 'agnes:chat-starters'

declare global {
  interface Window {
    agnesChatStarters?: { id: string; label: string; reason?: string }[]
  }
}

export async function chatStarters(client = homeDashboardApi(createApiClient(''))) {
  const [schedules, chats, generic] = await Promise.all([
    client.schedules().catch(() => null),
    recentChats().catch(() => []),
    client.suggestions().catch(() => []),
  ])
  return pickStarters({ results: agentResults(schedules), chats, generic }).map((item) => ({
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
