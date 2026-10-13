import type { ApiClient } from '../../api/client'
import { ApiError, unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type Prompt = components['schemas']['PromptGetResponse']
export type IwtFiles = components['schemas']['IwtFilesResponse']
export type PromptKind = 'install' | 'workspace' | 'facts-extraction'
export type PreviewSurface = 'setup' | 'llms_txt'
export type SourceMode = 'editor' | 'git'

export const PROMPT_KINDS: readonly PromptKind[] = ['install', 'workspace', 'facts-extraction']

export interface PromptsData {
  prompts: Partial<Record<PromptKind, Prompt>>
  files: IwtFiles
}

export function presentPrompts(data: PromptsData): [PromptKind, Prompt][] {
  return PROMPT_KINDS.flatMap((kind) => {
    const prompt = data.prompts[kind]
    return prompt ? [[kind, prompt] as [PromptKind, Prompt]] : []
  })
}

export function promptsApi(api: ApiClient) {
  const path = (kind: PromptKind) => ({ params: { path: { kind } } })
  const get = (kind: PromptKind) => unwrap(api.GET('/api/admin/prompts/{kind}', path(kind)))
  return {
    load: async (): Promise<PromptsData> => {
      const [install, workspace, facts, files] = await Promise.all([
        get('install'),
        get('workspace'),
        get('facts-extraction').catch((error: unknown) => {
          if (error instanceof ApiError && error.status === 501) return undefined
          throw error
        }),
        unwrap(api.GET('/api/admin/prompts/iwt-files')),
      ])
      return { prompts: { install, workspace, 'facts-extraction': facts }, files }
    },
    save: (kind: PromptKind, content: string) =>
      unwrap(api.PUT('/api/admin/prompts/{kind}', { ...path(kind), body: { content } })),
    reset: (kind: PromptKind) => unwrap(api.DELETE('/api/admin/prompts/{kind}', path(kind))),
    setSource: (kind: PromptKind, mode: SourceMode) =>
      unwrap(api.POST('/api/admin/prompts/{kind}/source', { ...path(kind), body: { mode } })),
    bindGit: (kind: PromptKind, gitPath: string) =>
      unwrap(
        api.POST('/api/admin/prompts/{kind}/bind-git', {
          ...path(kind),
          body: { git_path: gitPath },
        }),
      ),
    preview: async (kind: PromptKind, content: string, surface: PreviewSurface = 'setup') =>
      (
        await unwrap(
          api.POST('/api/admin/prompts/{kind}/preview', {
            ...path(kind),
            body: { content, surface },
          }),
        )
      ).content,
  }
}

export type PromptsApi = ReturnType<typeof promptsApi>

export function failureMessage(error: unknown): string {
  if (error instanceof ApiError && error.detail && typeof error.detail === 'object') {
    const hint = (error.detail as { hint?: unknown }).hint
    if (typeof hint === 'string') return hint
  }
  return error instanceof Error ? error.message : String(error)
}

export type Repository = components['schemas']['AdminInitialWorkspaceResponse']
export type RepositorySync = components['schemas']['AdminInitialWorkspaceSyncResponse']
export type RepositoryBody = components['schemas']['RegisterRequest']
export type AgentBinding = components['schemas']['AgentPromptBindingRow']

export function repositoryApi(api: ApiClient) {
  const agent = (agentId: string) => ({ params: { path: { agent_id: agentId } } })
  return {
    load: () => unwrap(api.GET('/api/admin/initial-workspace')),
    save: (body: RepositoryBody) => unwrap(api.POST('/api/admin/initial-workspace', { body })),
    remove: () =>
      unwrap(api.DELETE('/api/admin/initial-workspace', { params: { query: { purge: true } } })),
    sync: () => unwrap(api.POST('/api/admin/initial-workspace/sync')),
    agents: async () => (await unwrap(api.GET('/api/admin/agents/prompt-bindings'))).agents,
    bindAgent: (agentId: string, gitPath: string) =>
      unwrap(
        api.PUT('/api/admin/agents/{agent_id}/prompt-binding', {
          ...agent(agentId),
          body: { git_path: gitPath },
        }),
      ),
    unbindAgent: (agentId: string) =>
      unwrap(api.DELETE('/api/admin/agents/{agent_id}/prompt-binding', agent(agentId))),
  }
}

export type RepositoryApi = ReturnType<typeof repositoryApi>
