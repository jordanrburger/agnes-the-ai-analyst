import type { PickerAgent } from './api'
import { ownershipOf } from './agentIdentity'
import type { SharedAgentReach } from './landingApi'

interface ReachSummary {
  dataOpen: boolean
  otherOpen: boolean
  nothing: boolean
}

export const summarizeReach = (reach: SharedAgentReach | undefined): ReachSummary | null => {
  if (!reach || reach.unavailable) return null
  const areas = reach.areas
  if (areas.some((area) => area.unresolved)) return null
  return {
    dataOpen: areas.some((area) => area.area === 'data' && area.open_ended),
    otherOpen: areas.some((area) => area.area !== 'data' && area.open_ended),
    nothing: !areas.some(
      (area) => area.open_ended || area.items.length || area.hidden_count || area.hidden_label,
    ),
  }
}

export const ownerLeft = (agent: PickerAgent) => ownershipOf(agent)?.owner_active === false

export const trustLine = (
  agent: PickerAgent | undefined,
  reach: SharedAgentReach | undefined,
): string | null => {
  if (!agent || agent.mine !== false) return null
  const owner = agent.owner_name || ownershipOf(agent)?.owner_name || 'the owner'
  if (ownerLeft(agent)) {
    return `Paused because ${owner} left. An admin can transfer it to someone or delete it.`
  }
  const summary = summarizeReach(reach)
  if (!summary) return null
  if (summary.dataOpen) return `Answers with your access: anything you and ${owner} can both reach.`
  if (summary.nothing)
    return "Answers with your access. Nothing is attached yet, so it can't read data."
  if (summary.otherOpen) {
    return `Answers with your access. Data is limited to what ${owner} attached; its other areas are open-ended.`
  }
  return `Answers with your access, limited to what ${owner} attached.`
}
