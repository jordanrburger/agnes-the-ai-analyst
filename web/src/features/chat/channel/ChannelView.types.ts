import type { ApiClient } from '../../../api/client'

export interface ChannelViewProps {
  api: ApiClient
  channelId: string
  viewerEmail: string | undefined
  brand: string
  agentPanel: boolean
  onLeave: () => void
  threadId?: string | null
  onThreadChange?: (threadId: string | null) => void
  onRailChange?: () => void
}
