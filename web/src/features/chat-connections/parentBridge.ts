import {
  CONNECTION_AVAILABLE_MESSAGE,
  CONNECTIONS_CHANGED_MESSAGE,
} from '../agent-conversation/model'
import { sameOriginParent } from '../chat/railBridge'

export const tellConnectionsChanged = (agentId: string | null | undefined) =>
  sameOriginParent()?.postMessage(
    { type: CONNECTIONS_CHANGED_MESSAGE, agentId: agentId ?? null },
    window.location.origin,
  )

export const tellConnectionAvailable = (agentId: string, available: boolean) =>
  sameOriginParent()?.postMessage(
    { type: CONNECTION_AVAILABLE_MESSAGE, agentId, available },
    window.location.origin,
  )
