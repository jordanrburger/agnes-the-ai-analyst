import type { AgentPanel, PanelTab } from './api'
import { pluralize } from '../../patterns/pluralize'

export const TAB_LABEL: Record<PanelTab, string> = {
  about: 'About',
  schedules: 'Schedules',
  instructions: 'Instructions',
  handoffs: 'Handoffs',
}

export function relationLine(panel: AgentPanel): string {
  if (panel.relation === 'owner')
    return panel.kind === 'personal' ? 'Your personal agent' : 'Your agent'
  if (panel.relation === 'admin') return 'Admin view'
  return panel.owner_name ? `Shared by ${panel.owner_name}` : 'Shared with you'
}

export function otherChannelsLine(count: number): string | null {
  if (count <= 0) return null
  return pluralize(count, 'other team channel')
}

export function openEndedLine(panel: AgentPanel): string {
  if (panel.relation === 'recipient' && panel.owner_name)
    return `Everything you and ${panel.owner_name} can both reach`
  if (panel.relation === 'owner') return 'Everything you can reach'
  return 'Everything its owner can reach'
}
