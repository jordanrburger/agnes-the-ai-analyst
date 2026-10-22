import type { AgentAvatarState } from '../../patterns/AgentAvatar'

export function adminAvatarState(row: {
  failed?: boolean
  asking?: number
  stuck?: boolean
  running?: boolean
}): AgentAvatarState {
  if (row.failed) return 'error'
  if ((row.asking ?? 0) > 0) return 'attention'
  if (row.stuck || row.running) return 'working'
  return 'idle'
}
