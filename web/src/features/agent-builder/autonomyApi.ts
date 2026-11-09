import type { ApiClient } from '../../api/client'
import type { components } from '../../api/schema'
import { irreversible, unwrap } from '../../api/errors'
import {
  parseAgentFacts,
  type AgentFacts,
  type Approvals,
  type CancelResult,
  type CreateTrigger,
  type Credential,
  type Delivery,
  type Execution,
  type ExecutionBody,
  type PassthroughTool,
  type Run,
  type RunDetail,
  type RunPage,
  type RunReview,
  type Runtime,
  type Trigger,
  type TriggerWithSecret,
} from './autonomyModel'

export const RUNS_PAGE = 20

export type AgentApprovalLevel = components['schemas']['AgentApprovalLevel']

export function autonomyApi(api: ApiClient) {
  const slugPath = (slug: string) => ({ params: { path: { slug } } })
  const idPath = (agentId: string) => ({ params: { path: { agent_id: agentId } } })
  return {
    facts: async (agentId: string): Promise<AgentFacts> =>
      parseAgentFacts(await unwrap(api.GET('/api/v1/agents/{agent_id}', idPath(agentId)))),
    tools: (): Promise<PassthroughTool[]> => unwrap(api.GET('/api/mcp/passthrough/tools')),
    triggers: async (slug: string): Promise<Trigger[]> =>
      (await unwrap(api.GET('/api/v1/agents/{slug}/triggers', slugPath(slug)))).data,
    createTrigger: (slug: string, body: CreateTrigger): Promise<TriggerWithSecret> =>
      unwrap(api.POST('/api/v1/agents/{slug}/triggers', { ...slugPath(slug), body })),
    setTriggerEnabled: (slug: string, id: string, enabled: boolean): Promise<Trigger> =>
      unwrap(
        api.PATCH('/api/v1/agents/{slug}/triggers/{trigger_id}', {
          params: { path: { slug, trigger_id: id } },
          body: { enabled },
        }),
      ),
    deleteTrigger: (slug: string, id: string): Promise<unknown> =>
      unwrap(
        api.DELETE('/api/v1/agents/{slug}/triggers/{trigger_id}', {
          params: { path: { slug, trigger_id: id } },
        }),
      ),
    rotateTrigger: (slug: string, id: string): Promise<TriggerWithSecret> =>
      irreversible(
        api.POST('/api/v1/agents/{slug}/triggers/{trigger_id}/rotate-secret', {
          params: { path: { slug, trigger_id: id } },
        }),
      ),
    deliveries: async (slug: string, id: string): Promise<Delivery[]> =>
      (
        await unwrap(
          api.GET('/api/v1/agents/{slug}/triggers/{trigger_id}/deliveries', {
            params: { path: { slug, trigger_id: id }, query: { limit: 20 } },
          }),
        )
      ).data,
    myApprovalLevel: (agentId: string): Promise<AgentApprovalLevel> =>
      unwrap(api.GET('/api/me/preferences/approval-level/agents/{agent_id}', idPath(agentId))),
    setMyApprovalLevel: (
      agentId: string,
      level: AgentApprovalLevel['level'],
    ): Promise<AgentApprovalLevel> =>
      unwrap(
        api.PUT('/api/me/preferences/approval-level/agents/{agent_id}', {
          ...idPath(agentId),
          body: { level },
        }),
      ),
    approvals: (agentId: string): Promise<Approvals> =>
      unwrap(api.GET('/api/v1/agents/{agent_id}/tool-approvals', idPath(agentId))),
    saveApprovals: (agentId: string, approvals: string[]): Promise<Approvals> =>
      unwrap(
        api.PUT('/api/v1/agents/{agent_id}/tool-approvals', {
          ...idPath(agentId),
          body: { approvals },
        }),
      ),
    credentials: async (agentId: string): Promise<Credential[]> =>
      (await unwrap(api.GET('/api/v1/agents/{agent_id}/credentials', idPath(agentId)))).data,
    putCredential: (
      agentId: string,
      kind: string,
      ref: string,
      value: string,
      repos: string[],
      githubApp?: Record<string, unknown>,
    ): Promise<unknown> =>
      unwrap(
        api.PUT('/api/v1/agents/{agent_id}/credentials/{kind}/{ref}', {
          params: { path: { agent_id: agentId, kind, ref } },
          body: {
            value,
            ...(kind === 'git'
              ? {
                  config: {
                    allowed_repos: repos,
                    ...(githubApp ? { github_app: githubApp } : {}),
                  },
                }
              : {}),
          },
        }),
      ),
    removeCredential: (agentId: string, kind: string, ref: string): Promise<unknown> =>
      unwrap(
        api.DELETE('/api/v1/agents/{agent_id}/credentials/{kind}/{ref}', {
          params: { path: { agent_id: agentId, kind, ref } },
        }),
      ),
    execution: (agentId: string): Promise<Execution> =>
      unwrap(api.GET('/api/v1/agents/{agent_id}/execution-profile', idPath(agentId))),
    saveExecution: (agentId: string, body: ExecutionBody): Promise<Execution> =>
      unwrap(api.PUT('/api/v1/agents/{agent_id}/execution-profile', { ...idPath(agentId), body })),
    saveRuntime: async (agentId: string, runtime: Runtime): Promise<Runtime> =>
      parseAgentFacts(
        await unwrap(
          api.PUT('/api/v1/agents/{agent_id}', { ...idPath(agentId), body: { runtime } }),
        ),
      ).runtime,
    saveRunReview: async (agentId: string, runReview: RunReview): Promise<RunReview> =>
      parseAgentFacts(
        await unwrap(
          api.PUT('/api/v1/agents/{agent_id}', {
            ...idPath(agentId),
            body: { run_review: runReview },
          }),
        ),
      ).runReview,
    runs: (slug: string, cursor: string | null): Promise<RunPage> =>
      unwrap(
        api.GET('/api/v1/agents/{slug}/runs', {
          params: { path: { slug }, query: { limit: RUNS_PAGE, ...(cursor ? { cursor } : {}) } },
        }),
      ),
    run: (slug: string, runId: string): Promise<RunDetail> =>
      unwrap(
        api.GET('/api/v1/agents/{slug}/runs/{run_id}', {
          params: { path: { slug, run_id: runId } },
        }),
      ),
    acknowledge: (slug: string, runId: string): Promise<Run> =>
      unwrap(
        api.POST('/api/v1/agents/{slug}/runs/{run_id}/acknowledge', {
          params: { path: { slug, run_id: runId } },
        }),
      ),
    cancel: (runId: string): Promise<CancelResult> =>
      unwrap(
        api.POST('/api/v1/agent-runs/{run_id}/cancel', { params: { path: { run_id: runId } } }),
      ),
  }
}

export type AutonomyApi = ReturnType<typeof autonomyApi>
