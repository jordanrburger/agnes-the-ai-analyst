import type { QueryClient } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { ApiError, unwrap } from '../../api/errors'
import type { components } from '../../api/schema'
import { guardOn } from '../../bootstrap'
import { fetchAgentDetail } from '../agents-list/agentQueries'

export type AgentBudget = components['schemas']['MandateView']
export type AgentAdminTools = components['schemas']['AgentAdminTools']

type ApprovalLevel = components['schemas']['AgentApprovalLevel']['effective']

export interface AsksBefore {
  level: ApprovalLevel | null
  effective: ApprovalLevel
  limit: ApprovalLevel
}

export interface AgentSettings {
  name: string
  role: string
  instructions: string
  boundPath: string | null
  asksBefore: AsksBefore | null
}

export type SettingField = 'name' | 'role' | 'instructions' | 'asksBefore'

const textOf = (value: unknown): string => (typeof value === 'string' ? value : '')

const agentFieldsOf = (row: unknown): Omit<AgentSettings, 'asksBefore'> => {
  const field = (name: string): unknown =>
    row && typeof row === 'object' ? Reflect.get(row, name) : undefined
  const binding = field('prompt_binding')
  const path: unknown =
    binding && typeof binding === 'object' ? Reflect.get(binding, 'git_path') : null
  return {
    name: textOf(field('name')),
    role: textOf(field('role')),
    instructions: textOf(field('instructions')),
    boundPath: typeof path === 'string' ? path : null,
  }
}

const asksBeforeOf = ({
  level,
  effective,
  limit,
}: components['schemas']['AgentApprovalLevel']): AsksBefore => ({
  level: level ?? null,
  effective,
  limit,
})

export const ACCESS_MODES = [
  'tables_mode',
  'plugins_mode',
  'connections_mode',
  'memory_mode',
] as const
type AccessMode = (typeof ACCESS_MODES)[number]
type AccessModes = Partial<Record<AccessMode, 'all' | 'selected'>>

export const accessModeOf = (row: unknown, mode: AccessMode): 'all' | 'selected' | null => {
  const value: unknown = row && typeof row === 'object' ? Reflect.get(row, mode) : null
  return value === 'all' || value === 'selected' ? value : null
}

const idsOf = (row: unknown, field: 'knowledge' | 'connections'): string[] => {
  const value: unknown = row && typeof row === 'object' ? Reflect.get(row, field) : null
  return Array.isArray(value) ? value.filter((v): v is string => typeof v === 'string') : []
}

export function narrowedByKnowledge(
  before: readonly string[],
  after: readonly string[],
  memoryIds: ReadonlySet<string>,
): AccessMode[] {
  const held = new Set(before)
  const kept = new Set(after)
  const changed = [...after.filter((id) => !held.has(id)), ...before.filter((id) => !kept.has(id))]
  const narrowed: AccessMode[] = []
  if (changed.some((id) => !memoryIds.has(id))) narrowed.push('tables_mode')
  if (changed.some((id) => memoryIds.has(id))) narrowed.push('memory_mode')
  return narrowed
}

const switchedOff = (error: unknown) => error instanceof ApiError && error.status === 404

export function compactPanelApi(api: ApiClient) {
  const agentPath = (agentId: string) => ({ params: { path: { agent_id: agentId } } })
  const asksBefore = async (agentId: string): Promise<AsksBefore | null> => {
    if (!guardOn('approval_levels')) return null
    try {
      return asksBeforeOf(
        await unwrap(
          api.GET('/api/me/preferences/approval-level/agents/{agent_id}', agentPath(agentId)),
        ),
      )
    } catch (error) {
      if (switchedOff(error)) return null
      throw error
    }
  }
  const saveAgentField = async (
    agentId: string,
    field: Exclude<SettingField, 'asksBefore'>,
    value: AgentSettings,
  ): Promise<AgentSettings> => {
    const row = await unwrap(
      api.PUT('/api/v1/agents/{agent_id}', {
        ...agentPath(agentId),
        body: { [field]: value[field] },
      }),
    )
    return { ...agentFieldsOf(row), asksBefore: value.asksBefore }
  }
  const saveAsksBefore = async (agentId: string, value: AgentSettings): Promise<AgentSettings> => {
    const saved = await unwrap(
      api.PUT('/api/me/preferences/approval-level/agents/{agent_id}', {
        ...agentPath(agentId),
        body: { level: value.asksBefore?.level ?? null },
      }),
    )
    return { ...value, asksBefore: asksBeforeOf(saved) }
  }
  const heldAccess = (row: unknown, narrowed: readonly AccessMode[]): AccessModes =>
    Object.fromEntries(
      ACCESS_MODES.filter((mode) => !narrowed.includes(mode))
        .map((mode) => [mode, accessModeOf(row, mode)])
        .filter(([, value]) => value !== null),
    )
  const agentRow = (agentId: string) =>
    unwrap(api.GET('/api/v1/agents/{agent_id}', agentPath(agentId)))
  const otherAccess = async (agentId: string, edited: AccessMode): Promise<AccessModes> =>
    heldAccess(await agentRow(agentId), [edited])
  return {
    client: api,
    saveKnowledge: async (
      agentId: string,
      knowledge: string[],
      memoryIds: ReadonlySet<string> = new Set(),
    ) => {
      const row = await agentRow(agentId)
      const narrowed = narrowedByKnowledge(idsOf(row, 'knowledge'), knowledge, memoryIds)
      return unwrap(
        api.PUT('/api/v1/agents/{agent_id}', {
          ...agentPath(agentId),
          body: { knowledge, ...heldAccess(row, narrowed) },
        }),
      )
    },
    removeConnection: async (agentId: string, sourceId: string) => {
      const row = await agentRow(agentId)
      return unwrap(
        api.PUT('/api/v1/agents/{agent_id}', {
          ...agentPath(agentId),
          body: {
            connections: idsOf(row, 'connections').filter((id) => id !== sourceId),
            ...heldAccess(row, ['connections_mode']),
          },
        }),
      )
    },
    savePlugins: async (agentId: string, plugins: string[]) =>
      unwrap(
        api.PUT('/api/v1/agents/{agent_id}', {
          ...agentPath(agentId),
          body: { plugins, ...(await otherAccess(agentId, 'plugins_mode')) },
        }),
      ),
    adminTools: (agentId: string): Promise<AgentAdminTools> =>
      unwrap(api.GET('/api/me/preferences/admin-tools/agents/{agent_id}', agentPath(agentId))),
    setAdminTools: (agentId: string, enabled: boolean): Promise<AgentAdminTools> =>
      unwrap(
        api.PUT('/api/me/preferences/admin-tools/agents/{agent_id}', {
          ...agentPath(agentId),
          body: { enabled },
        }),
      ),
    budgets: (agentId: string): Promise<AgentBudget[]> =>
      unwrap(
        api.GET('/api/v1/wallet/mandates', {
          params: { query: { status: 'active', agent_id: agentId, usage: true } },
        }),
      ),
    settings: async (agentId: string, queryClient: QueryClient): Promise<AgentSettings> => {
      const [row, asks] = await Promise.all([
        fetchAgentDetail(queryClient, api, agentId),
        asksBefore(agentId),
      ])
      return { ...agentFieldsOf(row), asksBefore: asks }
    },
    saveSetting: (agentId: string, field: SettingField, value: AgentSettings) =>
      field === 'asksBefore'
        ? saveAsksBefore(agentId, value)
        : saveAgentField(agentId, field, value),
  }
}

export type CompactPanelApi = ReturnType<typeof compactPanelApi>
