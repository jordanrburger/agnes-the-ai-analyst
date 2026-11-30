import type {
  AgentTemplateDetail,
  AgentTemplateItem,
  AgentTemplateSection,
  TemplateCatalog,
  TemplateDraft,
} from './templateModel'
import { dataNames } from './templateModel'
import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'
import type { AgentsIndex } from './model'
import { z } from 'zod'

const createdAgent = z.object({ id: z.string(), name: z.string() })
export type CreatedAgent = z.infer<typeof createdAgent>

export type AgentReach = components['schemas']['AgentReachResponse']
export type AgentSchedule = components['schemas']['ScheduleRowOut']
export type AgentRun = components['schemas']['AgentRunOut']
export type AgentLook = components['schemas']['AgentAvatarLook']

export type AgentRunTranscript = components['schemas']['AgentRunTranscriptOut']
export type TranscriptMessage = components['schemas']['RunTranscriptMessageOut']

export interface AgentRunsPage {
  data: AgentRun[]
  has_more: boolean
  next_cursor: string | null
}

export type AgentTemplate = Pick<AgentTemplateItem, 'id' | 'name' | 'description'>

export function agentsListApi(api: ApiClient) {
  return {
    index: (): Promise<AgentsIndex> => unwrap(api.GET('/api/v1/agents/index')),
    reach: (agentId: string): Promise<AgentReach> =>
      unwrap(
        api.GET('/api/v1/agents/{agent_id}/reach', { params: { path: { agent_id: agentId } } }),
      ),
    schedules: async (agentId: string): Promise<AgentSchedule[]> =>
      (await unwrap(api.GET('/api/v1/agent-schedules'))).data.filter((s) => s.agent_id === agentId),
    runs: async (
      slug: string,
      cursor?: string,
      filter: { triggerRef?: string; triggerKind?: string; mine?: boolean; limit?: number } = {},
    ): Promise<AgentRunsPage> => {
      const page = await unwrap(
        api.GET('/api/v1/agents/{slug}/runs', {
          params: {
            path: { slug },
            query: {
              limit: filter.limit ?? 20,
              ...(cursor ? { cursor } : {}),
              ...(filter.triggerRef ? { trigger_ref: filter.triggerRef } : {}),
              ...(filter.triggerKind ? { trigger_kind: filter.triggerKind } : {}),
              ...(filter.mine ? { mine: true } : {}),
            },
          },
        }),
      )
      return { data: page.data, has_more: page.has_more, next_cursor: page.next_cursor ?? null }
    },
    run: (slug: string, runId: string): Promise<AgentRun> =>
      unwrap(
        api.GET('/api/v1/agents/{slug}/runs/{run_id}', {
          params: { path: { slug, run_id: runId } },
        }),
      ),
    transcript: (slug: string, runId: string, cursor?: string): Promise<AgentRunTranscript> =>
      unwrap(
        api.GET('/api/v1/agents/{slug}/runs/{run_id}/transcript', {
          params: { path: { slug, run_id: runId }, query: cursor ? { cursor } : {} },
        }),
      ),
    stopRun: (runId: string) =>
      unwrap(
        api.POST('/api/v1/agent-runs/{run_id}/cancel', { params: { path: { run_id: runId } } }),
      ),
    adminAddedGroups: async (agentId: string): Promise<string[]> =>
      (
        (
          await unwrap(
            api.GET('/api/sharing/{resource_type}/{resource_id}', {
              params: { path: { resource_type: 'agent', resource_id: agentId } },
            }),
          )
        ).locked_groups ?? []
      ).map((g) => g.name),
    duplicate: (agentId: string): Promise<DuplicatedAgent> =>
      unwrap(
        api.POST('/api/v1/agents/{agent_id}/duplicate', {
          params: { path: { agent_id: agentId } },
        }),
      ),
    remove: (agentId: string) =>
      unwrap(api.DELETE('/api/v1/agents/{agent_id}', { params: { path: { agent_id: agentId } } })),
    create: async (
      name: string,
      opts?: { createdVia?: 'agents_plus'; templateId?: string },
    ): Promise<CreatedAgent> =>
      createdAgent.parse(
        await unwrap(
          api.POST('/api/v1/agents', {
            body: {
              name,
              ...(opts?.createdVia ? { created_via: opts.createdVia } : {}),
              ...(opts?.templateId ? { template_entity_id: opts.templateId, knowledge: [] } : {}),
            },
          }),
        ),
      ),
    applyTemplate: (agentId: string, templateId: string) =>
      unwrap(
        api.POST('/api/v1/agents/{agent_id}/apply-template', {
          params: { path: { agent_id: agentId } },
          body: { template_id: templateId },
        }),
      ),
    rename: (agentId: string, name: string) =>
      unwrap(
        api.PUT('/api/v1/agents/{agent_id}', {
          params: { path: { agent_id: agentId } },
          body: { name },
        }),
      ),
    setListed: (agentId: string, listed: boolean) =>
      unwrap(
        api.PUT('/api/v1/agents/{agent_id}/listing', {
          params: { path: { agent_id: agentId } },
          body: { listed },
        }),
      ),
    markReady: (agentId: string) =>
      unwrap(
        api.PUT('/api/v1/agents/{agent_id}', {
          params: { path: { agent_id: agentId } },
          body: { status: 'ready' },
        }),
      ),
    templateCatalog: async (): Promise<TemplateCatalog> => {
      const data = await unwrap(api.GET('/api/v1/agent-templates'))
      return {
        sections: data.sections as AgentTemplateSection[],
        categories: data.categories ?? [],
        approvalRequired: data.share_approval_required ?? false,
      }
    },
    template: (templateId: string): Promise<AgentTemplateDetail> =>
      unwrap(
        api.GET('/api/v1/agent-templates/{template_id}', {
          params: { path: { template_id: templateId } },
        }),
      ) as Promise<AgentTemplateDetail>,
    saveTemplate: (
      agentId: string,
      draft: { name: string; description: string },
    ): Promise<AgentTemplateItem> =>
      unwrap(
        api.POST('/api/v1/agents/{agent_id}/template', {
          params: { path: { agent_id: agentId } },
          body: { ...draft, access: 'private' },
        }),
      ) as Promise<AgentTemplateItem>,
    editTemplate: (templateId: string, draft: Partial<TemplateDraft>): Promise<AgentTemplateItem> =>
      unwrap(
        api.PATCH('/api/v1/agent-templates/{template_id}', {
          params: { path: { template_id: templateId } },
          body: {
            ...draft,
            suggested_data:
              draft.suggested_data === undefined ? undefined : dataNames(draft.suggested_data),
          },
        }),
      ) as Promise<AgentTemplateItem>,
    updateTemplateFromAgent: (templateId: string, agentId?: string): Promise<AgentTemplateItem> =>
      unwrap(
        api.POST('/api/v1/agent-templates/{template_id}/update-from-agent', {
          params: { path: { template_id: templateId } },
          body: agentId ? { agent_id: agentId } : undefined,
        }),
      ) as Promise<AgentTemplateItem>,
    setLook: (
      agentId: string,
      look: { colour?: string; accessory?: string; shape?: string },
    ): Promise<AgentLook> =>
      unwrap(
        api.PUT('/api/v1/agents/{agent_id}/avatar', {
          params: { path: { agent_id: agentId } },
          body: look,
        }),
      ),
    resetLook: (agentId: string): Promise<AgentLook> =>
      unwrap(
        api.DELETE('/api/v1/agents/{agent_id}/avatar', { params: { path: { agent_id: agentId } } }),
      ),
    deleteTemplate: (templateId: string) =>
      unwrap(
        api.DELETE('/api/v1/agent-templates/{template_id}', {
          params: { path: { template_id: templateId } },
        }),
      ),
  }
}

export type DuplicatedAgent = components['schemas']['DuplicatedAgentOut']
export type AgentsListApi = ReturnType<typeof agentsListApi>
