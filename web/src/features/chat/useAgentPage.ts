import { useCallback, useEffect, useState } from 'react'
import type { OverflowMenuItem } from '../../patterns'
import { canChangeLook } from '../agents-list/AgentLookDialog'
import { builderHref, isRecipient, type AgentIndexRow } from '../agents-list/model'
import type { ScheduleRow } from '../agent-schedules/types'
import {
  AGENT_CONTEXT_MESSAGE,
  DELETE_MESSAGE,
  DUPLICATE_MESSAGE,
  LOOK_MESSAGE,
  PANEL_FOCUS_MESSAGE,
  PANEL_MESSAGE,
  PANEL_READY_MESSAGE,
  PANEL_STATE_MESSAGE,
  RUN_DETAILS_MESSAGE,
  SAVE_TEMPLATE_MESSAGE,
  SESSION_MESSAGE,
  SHARE_MESSAGE,
  type TopicItem,
} from '../agent-conversation/model'
import { AGENT_PANEL_BUTTON_ID } from './AgentPanelButton'

const tellParent = (message: Record<string, unknown>) =>
  window.parent.postMessage(message, window.location.origin)

export const openAgentRunDetails = (agentId: string | null, runId: string, inChat = false) => {
  window.dispatchEvent(new CustomEvent(RUN_DETAILS_MESSAGE, { detail: { runId, inChat } }))
  if (window.parent !== window) {
    tellParent({ type: RUN_DETAILS_MESSAGE, runId, inChat })
  } else if (agentId) {
    window.location.assign(
      `/agents?open=${encodeURIComponent(agentId)}&run=${encodeURIComponent(runId)}`,
    )
  }
}

export const PERSONAL_AGENT_SETTINGS_HREF = '/me/personal-agent'

export function agentPageMenu(
  agent: AgentIndexRow,
  tell: (message: Record<string, unknown>) => void,
  goTo: (href: string) => void,
): OverflowMenuItem[] {
  const owner = !isRecipient(agent) && agent.mine && agent.ownership.kind === 'mine'
  const named = !agent.is_default
  const say = (type: string) => () => tell({ type, agentId: agent.id })
  return [
    ...(owner && agent.personal_agent
      ? [{ label: 'Agent settings', onSelect: () => goTo(PERSONAL_AGENT_SETTINGS_HREF) }]
      : []),
    ...(owner && named && !agent.personal_agent
      ? [{ label: 'Share…', onSelect: say(SHARE_MESSAGE) }]
      : []),
    ...(owner && named && agent.editable
      ? [{ label: 'Edit agent', onSelect: () => goTo(builderHref(agent)) }]
      : []),
    ...(owner && canChangeLook(agent)
      ? [{ label: 'Change look…', onSelect: say(LOOK_MESSAGE) }]
      : []),
    ...(owner && named
      ? [{ label: 'Save as template…', onSelect: say(SAVE_TEMPLATE_MESSAGE) }]
      : []),
    ...(named ? [{ label: 'Duplicate', onSelect: say(DUPLICATE_MESSAGE) }] : []),
    ...(owner && named && agent.deletable
      ? [{ label: 'Delete…', danger: true, onSelect: say(DELETE_MESSAGE) }]
      : []),
  ]
}

export function useAgentPage(enabled: boolean) {
  const [open, setOpen] = useState(false)
  const [agent, setAgent] = useState<AgentIndexRow | null>(null)
  const [schedules, setSchedules] = useState<ScheduleRow[]>([])
  const [topics, setTopics] = useState<TopicItem[] | null>(null)
  useEffect(() => {
    if (!enabled) return
    const onMessage = (event: MessageEvent) => {
      if (event.origin !== window.location.origin || event.source !== window.parent) return
      const data: unknown = event.data
      if (typeof data !== 'object' || data === null) return
      const type = Reflect.get(data, 'type')
      if (type === PANEL_STATE_MESSAGE) setOpen(Reflect.get(data, 'open') === true)
      else if (type === PANEL_FOCUS_MESSAGE) document.getElementById(AGENT_PANEL_BUTTON_ID)?.focus()
      else if (type === AGENT_CONTEXT_MESSAGE) {
        const row: unknown = Reflect.get(data, 'agent')
        if (row && typeof row === 'object' && typeof Reflect.get(row, 'id') === 'string') {
          setAgent(row as AgentIndexRow)
          const rows: unknown = Reflect.get(data, 'schedules')
          setSchedules(Array.isArray(rows) ? (rows as ScheduleRow[]) : [])
          const items: unknown = Reflect.get(data, 'topics')
          setTopics(Array.isArray(items) ? (items as TopicItem[]) : null)
        }
      }
    }
    window.addEventListener('message', onMessage)
    tellParent({ type: PANEL_READY_MESSAGE })
    return () => window.removeEventListener('message', onMessage)
  }, [enabled])
  const toggle = useCallback(() => tellParent({ type: PANEL_MESSAGE, open: 'toggle' }), [])
  const show = useCallback(() => tellParent({ type: PANEL_MESSAGE, open: true }), [])
  const goTo = useCallback((href: string) => window.parent.location.assign(href), [])
  const menu = agent && enabled ? agentPageMenu(agent, tellParent, goTo) : []
  const tellSession = useCallback(
    (agentId: string, sessionId: string, pinned: boolean) =>
      tellParent({ type: SESSION_MESSAGE, agentId, sessionId, pinned }),
    [],
  )
  return {
    open,
    toggle,
    show,
    menu,
    agent: enabled ? agent : null,
    schedules,
    topics: enabled ? topics : null,
    tellSession,
  }
}
