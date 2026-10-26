export const OPEN = 'agnes:agent-panel-open'
export const CLOSE = 'agnes:agent-panel-close'
export const SHOWN = 'agnes:agent-panel-shown'
export const CONTEXT = 'agnes:agent-panel-context'
export const SIDE_PANEL_OPEN = 'chat:side-panel-open'
export const TENANT = 'agent-panel'

export interface PanelTarget {
  agentId: string
  tab?: string
}

export function asPanelTarget(detail: unknown): PanelTarget | null {
  if (typeof detail !== 'object' || detail === null) return null
  const d = detail as Record<string, unknown>
  if (typeof d.agentId !== 'string' || !d.agentId) return null
  return typeof d.tab === 'string' && d.tab
    ? { agentId: d.agentId, tab: d.tab }
    : { agentId: d.agentId }
}

export function asContextAgent(detail: unknown): string | null {
  if (typeof detail !== 'object' || detail === null) return null
  const id = (detail as Record<string, unknown>).agentId
  return typeof id === 'string' && id ? id : null
}
