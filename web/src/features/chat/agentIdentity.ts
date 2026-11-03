import type { PickerAgent, SessionRow } from './api'
import { pluralWord, pluralize } from '../../patterns/pluralize'

export const ARTIFACT_BOUND_LABEL = 'About this artifact'
export const ARTIFACT_BOUND_HINT = "This conversation answers from the artifact's own instructions"

export interface SharedLine {
  text: string
  href: string
}

export const unavailableToolsText = (count: number): string | null =>
  count <= 0
    ? null
    : `${pluralize(count, 'tool')} ${pluralWord(count, "isn't", "aren't")} available to you`

const groupName = (group: string | { name: string }) =>
  typeof group === 'string' ? group : group.name

const viaPhrase = (groups: readonly string[]) => {
  if (groups.length === 1) return groups[0] ?? ''
  if (groups.length === 2) return `${groups[0]} and ${groups[1]}`
  return `${groups[0]} +${groups.length - 1}`
}

export const ownershipOf = (agent: PickerAgent) => agent.ownership ?? agent.card?.ownership ?? null

export const isArtifactBound = (row: SessionRow | undefined) =>
  row?.artifact_chat?.bound === true && !row.profile_context?.version

export const isAgentPaused = (agent: PickerAgent | undefined) =>
  agent?.mine === false && ownershipOf(agent)?.owner_active === false

export const pausedLine = (agent: PickerAgent) => {
  const owner = agent.owner_name || ownershipOf(agent)?.owner_name || 'the owner'
  return `Paused because ${owner} left. An admin can transfer it to someone or delete it.`
}

export const sharedAgentLine = (agent: PickerAgent | undefined): SharedLine | null => {
  if (!agent || agent.mine !== false) return null
  const ownership = ownershipOf(agent)
  const owner = agent.owner_name || ownership?.owner_name
  const groups = (ownership?.via_groups ?? []).map(groupName).filter(Boolean)
  const via =
    groups.length > 0
      ? ` · via ${viaPhrase(groups)}`
      : ownership?.via_everyone
        ? ' · shared with everyone'
        : ''
  return {
    text: `${owner ? `${owner}'s agent` : 'Shared agent'}${via}`,
    href: `/agents?open=${encodeURIComponent(agent.id)}`,
  }
}
