import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type AgentStatus = components['schemas']['PersonalAgentStatus']
export type AgentSettings = components['schemas']['PersonalAgentSettings']
export type AgentSettingsUpdate = components['schemas']['PersonalAgentSettingsUpdate']
export type Digest = components['schemas']['DigestOut']
export type DigestItem = components['schemas']['DigestItemOut']
export type SkippedEvent = components['schemas']['SkippedEventOut']
export type Wake = components['schemas']['BatchItem']
export type Rule = components['schemas']['RuleItem']

export const agentKeys = {
  status: ['me', 'personal-agent'] as const,
  settings: ['me', 'personal-agent', 'settings'] as const,
  digests: ['me', 'personal-agent', 'digests'] as const,
  rules: ['me', 'personal-agent', 'rules'] as const,
}

export function personalAgentApi(api: ApiClient) {
  return {
    status: () => unwrap(api.GET('/api/me/artifact-updates')),
    settings: () => unwrap(api.GET('/api/me/artifact-updates/settings')),
    digests: () => unwrap(api.GET('/api/me/artifact-updates/digests')),
    digest: (id: string) =>
      unwrap(
        api.GET('/api/me/artifact-updates/digests/{digest_id}', {
          params: { path: { digest_id: id } },
        }),
      ),
    update: (body: AgentSettingsUpdate) =>
      unwrap(api.PATCH('/api/me/artifact-updates/settings', { body })),
    confirmRule: (ruleId: string) =>
      unwrap(
        api.POST('/api/me/artifact-updates/rules/{rule_id}/confirmation', {
          params: { path: { rule_id: ruleId } },
        }),
      ),
    rejectRule: (ruleId: string) =>
      unwrap(
        api.POST('/api/me/artifact-updates/rules/{rule_id}/rejection', {
          params: { path: { rule_id: ruleId } },
        }),
      ),
    reportMissed: (eventId: string) =>
      unwrap(api.POST('/api/me/artifact-updates/missed', { body: { event_id: eventId } })),
  }
}

export type PersonalAgentApi = ReturnType<typeof personalAgentApi>
