import type { AgentPanel, PanelTab } from './api'

export const TAB_LABEL: Record<PanelTab, string> = {
  about: 'About',
  schedules: 'Schedules',
  instructions: 'Instructions',
}

export function relationLine(panel: AgentPanel): string {
  if (panel.relation === 'owner')
    return panel.kind === 'personal' ? 'Your personal agent' : 'Your agent'
  if (panel.relation === 'admin') return 'Admin view'
  return panel.owner_name ? `Shared by ${panel.owner_name}` : 'Shared with you'
}

export function otherChannelsLine(count: number): string | null {
  if (count <= 0) return null
  return count === 1 ? '1 other team channel' : `${count} other team channels`
}

export function openEndedLine(panel: AgentPanel): string {
  if (panel.relation === 'recipient' && panel.owner_name)
    return `Everything you and ${panel.owner_name} can both reach`
  if (panel.relation === 'owner') return 'Everything you can reach'
  return 'Everything its owner can reach'
}
