import type { ApiClient } from '../../api/client'
import type { components } from '../../api/schema'
import { unwrap } from '../../api/errors'
import {
  parseIssued,
  type IssuedToken,
  type Mandate,
  type MandateCreate,
  type MandateUpdate,
} from './spendingModel'

export type InstructionArtifact = components['schemas']['InstructionArtifactResponse']
export type VoiceSettings = components['schemas']['VoiceSettingsResponse']
export type VoiceBody = components['schemas']['VoiceSettingsBody']
export type ActionTool = components['schemas']['ActionToolOut']
export type ArtifactHit = components['schemas']['ArtifactListItem']

export function moreApi(api: ApiClient) {
  const agentPath = (agentId: string) => ({ params: { path: { agent_id: agentId } } })
  const mandatePath = (id: string) => ({ params: { path: { mandate_id: id } } })
  return {
    mandates: (agentId: string): Promise<Mandate[]> =>
      unwrap(
        api.GET('/api/v1/wallet/mandates', {
          params: { query: { status: 'active', limit: 500, agent_id: agentId } },
        }),
      ),
    createMandate: (body: MandateCreate): Promise<Mandate> =>
      unwrap(api.POST('/api/v1/wallet/mandates', { body })),
    updateMandate: (id: string, body: MandateUpdate): Promise<Mandate> =>
      unwrap(api.PATCH('/api/v1/wallet/mandates/{mandate_id}', { ...mandatePath(id), body })),
    revokeMandate: (id: string): Promise<unknown> =>
      unwrap(api.DELETE('/api/v1/wallet/mandates/{mandate_id}', mandatePath(id))),
    funding: (agentId: string) =>
      unwrap(api.GET('/api/v1/wallet/funding', { params: { query: { agent_id: agentId } } })),
    purchases: (agentId: string, cursor: string | null) =>
      unwrap(
        api.GET('/api/v1/wallet/my/purchases', {
          params: { query: { limit: 50, agent: agentId, ...(cursor ? { cursor } : {}) } },
        }),
      ),
    groups: () => unwrap(api.GET('/api/sharing/groups')),
    createToken: async (agentId: string, name: string, days: number): Promise<IssuedToken | null> =>
      parseIssued(
        await unwrap(
          api.POST('/api/v1/agents/{agent_id}/tokens', {
            ...agentPath(agentId),
            body: { name, expires_in_days: days },
          }),
        ),
      ),
    instructionArtifact: (agentId: string): Promise<InstructionArtifact> =>
      unwrap(api.GET('/api/v1/agents/{agent_id}/instruction-artifact', agentPath(agentId))),
    bindArtifact: (agentId: string, artifactId: string): Promise<InstructionArtifact> =>
      unwrap(
        api.PUT('/api/v1/agents/{agent_id}/instruction-artifact', {
          ...agentPath(agentId),
          body: { artifact_id: artifactId },
        }),
      ),
    unbindArtifact: (agentId: string): Promise<unknown> =>
      unwrap(api.DELETE('/api/v1/agents/{agent_id}/instruction-artifact', agentPath(agentId))),
    searchArtifacts: async (q: string): Promise<ArtifactHit[]> =>
      (
        await unwrap(
          api.GET('/api/artifacts', {
            params: {
              query: { view: 'all', include_trashed: false, limit: 20, ...(q ? { q } : {}) },
            },
          }),
        )
      ).data.filter((hit) => hit.status !== 'trashed'),
    voice: (agentId: string): Promise<VoiceSettings> =>
      unwrap(api.GET('/api/v1/agents/{agent_id}/voice-settings', agentPath(agentId))),
    saveVoice: (agentId: string, body: VoiceBody): Promise<VoiceSettings> =>
      unwrap(api.PUT('/api/v1/agents/{agent_id}/voice-settings', { ...agentPath(agentId), body })),
    actionTools: async (agentId: string): Promise<ActionTool[]> =>
      (await unwrap(api.GET('/api/v1/agents/{agent_id}/action-tools', agentPath(agentId)))).tools,
    agentRaw: (agentId: string): Promise<unknown> =>
      unwrap(api.GET('/api/v1/agents/{agent_id}', agentPath(agentId))),
    saveActionPolicy: (
      agentId: string,
      policy: Record<string, Record<string, unknown>>,
    ): Promise<unknown> =>
      unwrap(
        api.PUT('/api/v1/agents/{agent_id}', {
          ...agentPath(agentId),
          body: { action_policy: policy },
        }),
      ),
  }
}

export type MoreApi = ReturnType<typeof moreApi>
