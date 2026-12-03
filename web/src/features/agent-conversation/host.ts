import { createContext, useContext, useEffect, useRef } from 'react'
import type { AgentIndexRow } from '../agents-list/model'
import type { ScheduleRow } from '../agent-schedules/types'
import type { PanelConversation, PanelFileAction } from './model'
import type { ScheduleHint } from '../agents-list/revealHints'

export interface AgentMenuActions {
  share: () => void
  changeLook: () => void
  duplicate: () => void
  remove: () => void
}

export interface ConnectionPickRequest {
  n: number
  sourceId?: string
  fixHref?: string
}

export interface AgentConversationHost {
  active: boolean
  revealed?: boolean
  agent: AgentIndexRow | null
  schedules: readonly ScheduleRow[]
  scheduleHint?: ScheduleHint | null
  schedulesReady?: boolean
  topicsVersion: number
  panelOpen: boolean
  showRun: { id: string; n: number } | null
  fileAction: { n: number; request: PanelFileAction } | null
  connectionPick: ConnectionPickRequest | null
  actions: AgentMenuActions
  onPanel: (open: boolean | 'toggle') => void
  onRunDetails: (runId: string, inChat: boolean) => void
  onSession: (sessionId: string | null, pinned: boolean, picked?: boolean) => void
  onArtifacts: (conversation: PanelConversation) => void
  onHistoryPainted: () => void
  onConnectionAvailable: (agentId: string, available: boolean) => void
  onConnectionsChanged: (agentId: string | null) => void
  onSchedulesChanged: (agentId: string) => void
  onMarkHandled: (schedule: ScheduleRow) => void
  onAgentCreated: () => void
  onAgentDeleted: (agentId: string) => void
  onUnsavedChange: (unsaved: boolean) => void
  onBack?: () => void
}

export const AgentConversationHostContext = createContext<AgentConversationHost | null>(null)

export const useAgentConversationHost = () => useContext(AgentConversationHostContext)

export const useConversationActive = () => useContext(AgentConversationHostContext)?.active ?? true

export const useHostRequest = <T extends object>(
  request: T | null | undefined,
  handle: (request: T) => void,
  ready = true,
) => {
  const handled = useRef<T | null>(null)
  const latest = useRef(handle)
  latest.current = handle
  useEffect(() => {
    if (!ready || !request || handled.current === request) return
    handled.current = request
    latest.current(request)
  }, [request, ready])
}
