import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type AgentBudget = components['schemas']['MandateView']

export interface AgentSettings {
  instructions: string
  tokenCap: number | null
  boundPath: string | null
}

export type SettingsPatch = { instructions: string } | { token_budget_monthly: number | null }

const settingsOf = (row: unknown): AgentSettings => {
  const field = (name: string): unknown =>
    row && typeof row === 'object' ? Reflect.get(row, name) : undefined
  const instructions = field('instructions')
  const cap = Number(field('token_budget_monthly'))
  const binding = field('prompt_binding')
  const path: unknown =
    binding && typeof binding === 'object' ? Reflect.get(binding, 'git_path') : null
  return {
    instructions: typeof instructions === 'string' ? instructions : '',
    tokenCap: cap > 0 ? cap : null,
    boundPath: typeof path === 'string' ? path : null,
  }
}

export function compactPanelApi(api: ApiClient) {
  const agentPath = (agentId: string) => ({ params: { path: { agent_id: agentId } } })
  return {
    budgets: (agentId: string): Promise<AgentBudget[]> =>
      unwrap(
        api.GET('/api/v1/wallet/mandates', {
          params: { query: { status: 'active', agent_id: agentId, usage: true } },
        }),
      ),
    settings: async (agentId: string): Promise<AgentSettings> =>
      settingsOf(await unwrap(api.GET('/api/v1/agents/{agent_id}', agentPath(agentId)))),
    saveSettings: async (agentId: string, body: SettingsPatch): Promise<AgentSettings> =>
      settingsOf(
        await unwrap(api.PUT('/api/v1/agents/{agent_id}', { ...agentPath(agentId), body })),
      ),
  }
}

export type CompactPanelApi = ReturnType<typeof compactPanelApi>
