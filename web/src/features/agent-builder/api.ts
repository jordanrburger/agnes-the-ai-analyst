import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import { agentsListApi } from '../agents-list/api'
import { agentPayload, parseAgent, type BuilderAgent, type PageContext } from './model'

export function agentBuilderApi(api: ApiClient) {
  const list = agentsListApi(api)
  return {
    context: (template?: string): Promise<PageContext> =>
      unwrap(
        api.GET('/api/v1/agent-builder/page-context', {
          params: { query: template ? { template } : {} },
        }),
      ),
    agent: async (agentId: string): Promise<BuilderAgent> =>
      parseAgent(
        await unwrap(
          api.GET('/api/v1/agents/{agent_id}', { params: { path: { agent_id: agentId } } }),
        ),
      ),
    index: list.index,
    save: async (agent: BuilderAgent): Promise<BuilderAgent> =>
      parseAgent(
        await unwrap(
          api.PUT('/api/v1/agents/{agent_id}', {
            params: { path: { agent_id: agent.id } },
            body: agentPayload(agent, { creating: false }),
          }),
        ),
      ),
    create: async (agent: BuilderAgent, templateId?: string): Promise<BuilderAgent> => {
      const { name = 'Untitled', ...rest } = agentPayload(agent, { creating: true })
      return parseAgent(
        await unwrap(
          api.POST('/api/v1/agents', {
            body: {
              ...rest,
              name,
              created_via: 'builder',
              ...(templateId ? { template_entity_id: templateId } : {}),
            },
          }),
        ),
      )
    },
    remove: list.remove,
    saveTemplate: list.saveTemplate,
  }
}

export type AgentBuilderApi = ReturnType<typeof agentBuilderApi>
