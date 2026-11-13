import type { AgentComputer, AgentPanel, PanelTab } from './api'
import type { Computer } from '../computers/model'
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

export const OWN_COMPUTER = 'own'
export const DEFAULT_COMPUTER = ''

const SOURCE_LINE: Record<AgentComputer['source'], string> = {
  own: 'It works on a computer of its own.',
  shared: 'It shares this computer with your other agents.',
  owner_default: 'It works on your default computer until its first run creates its own.',
  none: 'It has no computer yet. Start creates one of its own.',
}

export const computerSourceLine = (answer: AgentComputer): string => SOURCE_LINE[answer.source]

export function assignmentOf(answer: AgentComputer): string {
  if ((answer.source === 'own' || answer.source === 'shared') && answer.computer)
    return answer.computer.id
  return DEFAULT_COMPUTER
}

export function computerChoices(
  answer: AgentComputer,
  computers: readonly Pick<Computer, 'id' | 'name' | 'is_default'>[],
): { value: string; label: string }[] {
  const ownId = answer.source === 'own' ? answer.computer?.id : undefined
  const choices = [{ value: DEFAULT_COMPUTER, label: 'My computer · default' }]
  if (!ownId) choices.push({ value: OWN_COMPUTER, label: '+ New computer for this agent' })
  for (const computer of computers) {
    if (computer.is_default) continue
    choices.push({
      value: computer.id,
      label: computer.id === ownId ? `${computer.name} (its own)` : computer.name,
    })
  }
  return choices
}

export const OLD_MACHINE_LINE = 'Existing conversations stay on the old machine.'

export function computerChips(computer: {
  browser: boolean
  allowed_sites?: string[]
  agents?: unknown[]
}): string[] {
  const chips: string[] = []
  if (computer.browser) chips.push('Browser')
  const sites = computer.allowed_sites?.length ?? 0
  if (sites > 0) chips.push(pluralize(sites, 'allowed site'))
  const agents = computer.agents?.length ?? 0
  if (agents > 1) chips.push(`Shared with ${pluralize(agents - 1, 'other agent')}`)
  return chips
}
