import type { reachGroups } from '../agents-list/AgentDetail'

export type ReachItem = ReturnType<typeof reachGroups>[number]['items'][number]

export function itemTrouble(item: ReachItem, owner: string | null): string | null {
  if (item.deleted) return 'deleted'
  if (item.state === 'expired') return 'sign-in expired'
  if (item.state === 'not_connected') return 'not connected'
  if (
    owner &&
    item.acts_as_owner &&
    (item.owner_state === 'expired' || item.owner_state === 'not_connected')
  )
    return `not connected for ${owner}`
  return null
}
