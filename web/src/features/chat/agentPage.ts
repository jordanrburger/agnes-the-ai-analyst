import type { OverflowMenuItem } from '../../patterns'
import type { AgentMenuActions } from '../agent-conversation/host'
import { canChangeLook } from '../agents-list/AgentLookDialog'
import { builderRetired, isRecipient, settingsHref, type AgentIndexRow } from '../agents-list/model'

export const openAgentRunDetails = (
  inHost: ((runId: string, inChat: boolean) => void) | null,
  agentId: string | null,
  runId: string,
  inChat = false,
) => {
  if (inHost) inHost(runId, inChat)
  else if (window.parent === window && agentId)
    window.location.assign(
      `/agents?open=${encodeURIComponent(agentId)}&run=${encodeURIComponent(runId)}`,
    )
}

export const PERSONAL_AGENT_SETTINGS_HREF = '/me/personal-agent'

export const ARTIFACT_WATCHING_LABEL = 'Artifact watching'

export const personalAgentSettingsHref = (agentId?: string | null): string =>
  agentId
    ? `${PERSONAL_AGENT_SETTINGS_HREF}?${new URLSearchParams({ from: agentId }).toString()}`
    : PERSONAL_AGENT_SETTINGS_HREF

export function agentPageMenu(agent: AgentIndexRow, actions: AgentMenuActions): OverflowMenuItem[] {
  const owner = !isRecipient(agent) && agent.mine && agent.ownership.kind === 'mine'
  const named = !agent.is_default
  return [
    ...(owner && agent.personal_agent
      ? [{ label: ARTIFACT_WATCHING_LABEL, href: personalAgentSettingsHref(agent.id) }]
      : []),
    ...(owner && named && !agent.personal_agent
      ? [{ label: 'Share…', onSelect: actions.share }]
      : []),
    ...(owner && named && agent.editable
      ? [
          {
            label: builderRetired() ? 'Advanced settings' : 'Edit agent',
            href: settingsHref(agent),
          },
        ]
      : []),
    ...(owner && canChangeLook(agent)
      ? [{ label: 'Change look…', onSelect: actions.changeLook }]
      : []),
    ...(owner && named ? [{ label: 'Save as template…', onSelect: actions.saveTemplate }] : []),
    ...(named ? [{ label: 'Duplicate', onSelect: actions.duplicate }] : []),
    ...(owner && named && agent.deletable
      ? [{ label: 'Delete…', danger: true, onSelect: actions.remove }]
      : []),
    ...(actions.listing && isRecipient(agent)
      ? [
          {
            label: agent.listed === false ? 'Add to your list' : 'Remove from your list',
            onSelect: actions.listing,
          },
        ]
      : []),
  ]
}
