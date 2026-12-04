import type { QueryClient } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import type { components } from '../../api/schema'
import { unwrap } from '../../api/errors'
import { agentSchedulesApi } from '../agent-schedules/api'
import type { AgentFix } from './model'
import { signInPopup, type SignInResult } from './signIn'

type ToolApprovals = components['schemas']['ToolApprovalsResponse']
type ToolAvailable = components['schemas']['ToolApprovalAvailable']

export const AGENT_DATA_KEYS: ReadonlySet<string> = new Set([
  'agent-schedules',
  'agents-index',
  'agent-runs',
  'agent-runs-recent',
  'conversation-run',
  'conversation-run-card',
  'home-dashboard',
  'notifications',
])

export function refreshAgentData(queryClient: QueryClient): Promise<void> {
  return queryClient.invalidateQueries({
    predicate: (query) => AGENT_DATA_KEYS.has(String(query.queryKey[0])),
  })
}

export function matchTool(available: ToolAvailable[], tool: string): ToolAvailable | null {
  const name = tool.toLowerCase()
  const parts = name.split('__')
  const tail = parts.pop() ?? name
  const server = parts.pop()
  const lower = (value: unknown) => String(value || '').toLowerCase()
  const exact = available.filter((item) => lower(item.key) === name || lower(item.label) === name)
  if (exact.length === 1) return exact[0] ?? null
  const segments = tool.split('__')
  const namespaced = segments.length >= 3 && segments[0]?.toLowerCase() === 'mcp'
  const runServer = namespaced ? segments[1]?.toLowerCase() : undefined
  const runName = namespaced ? segments.slice(2).join('__') : tool
  const hits = available.filter((item) => {
    if (runServer === 'agnes' && item.kind === 'passthrough')
      return item.run_names.includes(runName)
    const key = lower(item.key)
    return lower(item.label) === tail || key.slice(key.lastIndexOf(':') + 1) === tail
  })
  if (hits.length <= 1) return hits[0] ?? null
  const fromServer = server
    ? hits.filter((item) => {
        const key = lower(item.key)
        return lower(item.source) === server || key.slice(0, key.lastIndexOf(':')) === server
      })
    : []
  return fromServer.length === 1 ? (fromServer[0] ?? null) : null
}

export function agentFixApi(api: ApiClient) {
  const schedules = agentSchedulesApi(api)
  const path = (agentId: string) => ({ params: { path: { agent_id: agentId } } })
  return {
    runNow: (slug: string, scheduleId: string) => schedules.runNow(slug, scheduleId),
    acknowledge: (scheduleId: string, options: { keepalive?: boolean } = {}) =>
      schedules.acknowledgeAttention(scheduleId, options),
    acknowledgeRun: (slug: string, runId: string) => schedules.acknowledgeRun(slug, runId),
    unacknowledgeRun: (slug: string, runId: string) => schedules.unacknowledgeRun(slug, runId),
    approvals: (agentId: string): Promise<ToolApprovals> =>
      unwrap(api.GET('/api/v1/agents/{agent_id}/tool-approvals', path(agentId))),
    setApprovals: (agentId: string, approvals: string[]): Promise<ToolApprovals> =>
      unwrap(
        api.PUT('/api/v1/agents/{agent_id}/tool-approvals', {
          ...path(agentId),
          body: { approvals },
        }),
      ),
    retryTask: (taskId: string) =>
      unwrap(
        api.POST('/api/v1/agent-tasks/{task_id}/retry', { params: { path: { task_id: taskId } } }),
      ),
    answerQuestion: (questionId: string, text: string) =>
      unwrap(
        api.POST('/api/v1/agent-questions/{question_id}/answer', {
          params: { path: { question_id: questionId } },
          body: { text },
        }),
      ),
    decideConnectionAccess: (
      requestId: string,
      decision: 'approve' | 'decline',
      options: { keepalive?: boolean } = {},
    ) =>
      unwrap(
        api.PATCH('/api/admin/connection-access-requests/{request_id}', {
          params: { path: { request_id: requestId } },
          body: { decision },
          ...(options.keepalive ? { keepalive: true } : {}),
        }),
      ),
  }
}

export type AgentFixApi = ReturnType<typeof agentFixApi>

export interface FixOutcome {
  resolved: boolean
  message?: string
  follow?: string
  runAgain?: () => Promise<unknown>
  undo?: () => Promise<unknown>
}

export interface FixDeps {
  client: AgentFixApi
  signIn?: (sourceId: string) => Promise<SignInResult>
}

const who = (fix: AgentFix) => fix.agentName || 'the agent'

function rerun(client: AgentFixApi, fix: AgentFix) {
  const { slug, scheduleId } = fix
  return slug && scheduleId ? () => client.runNow(slug, scheduleId) : undefined
}

async function settle(
  client: AgentFixApi,
  fix: AgentFix,
): Promise<(() => Promise<unknown>) | undefined> {
  try {
    if (fix.runId && fix.slug) {
      const { runId, slug } = fix
      await client.acknowledgeRun(slug, runId)
      return () => client.unacknowledgeRun(slug, runId)
    }
    if (fix.settles && fix.scheduleId) await client.acknowledge(fix.scheduleId)
  } catch {
    return undefined
  }
  return undefined
}

const approvalQueues = new Map<string, Promise<unknown>>()

function inApprovalOrder<T>(agentId: string, step: () => Promise<T>): Promise<T> {
  const next = (approvalQueues.get(agentId) ?? Promise.resolve()).then(step, step)
  approvalQueues.set(
    agentId,
    next.catch(() => undefined),
  )
  return next
}

async function changeApproval(
  client: AgentFixApi,
  agentId: string,
  key: string,
  granted: boolean,
): Promise<void> {
  const { approvals } = await client.approvals(agentId)
  const has = approvals.includes(key)
  if (granted === has) return
  await client.setApprovals(
    agentId,
    granted ? [...approvals, key] : approvals.filter((k) => k !== key),
  )
}

export async function applyFix(fix: AgentFix, deps: FixDeps): Promise<FixOutcome> {
  const { client } = deps
  if (fix.kind === 'retry' && fix.slug && fix.scheduleId) {
    await client.runNow(fix.slug, fix.scheduleId)
    await settle(client, fix)
    return { resolved: true, message: `Running ${who(fix)} again` }
  }
  if (fix.kind === 'allow_tool' && fix.agentId && fix.tool) {
    const agentId = fix.agentId
    const tool = fix.tool
    const granted = await inApprovalOrder(agentId, async () => {
      const current = await client.approvals(agentId)
      const match = matchTool(current.available, tool)
      if (!match) return null
      const had = current.approvals.includes(match.key)
      if (!had) await client.setApprovals(agentId, [...current.approvals, match.key])
      return { hit: match, had }
    })
    if (!granted) return { resolved: false, follow: fix.href }
    const { hit } = granted
    const reopen = await settle(client, fix)
    const restore = granted.had
      ? undefined
      : () => inApprovalOrder(agentId, () => changeApproval(client, agentId, hit.key, false))
    return {
      resolved: true,
      message: `Allowed ${hit.label} for ${who(fix)}`,
      runAgain: rerun(client, fix),
      undo: restore
        ? async () => {
            await restore()
            if (reopen) await reopen()
          }
        : undefined,
    }
  }
  if (fix.kind === 'sign_in' && fix.sourceId) {
    const result = await (deps.signIn ?? signInPopup)(fix.sourceId)
    if (result === 'blocked') return { resolved: false, follow: fix.href }
    if (result === 'closed') return { resolved: false }
    if (result === 'failed')
      throw new Error(`Signing in to ${fix.sourceName ?? 'the connection'} did not finish`)
    await settle(client, fix)
    return {
      resolved: true,
      message: `Signed in to ${fix.sourceName ?? 'the connection'}`,
      runAgain: rerun(client, fix),
    }
  }
  return { resolved: false, follow: fix.href }
}
