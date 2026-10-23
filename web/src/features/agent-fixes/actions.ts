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
  const tail = name.split('__').pop() ?? name
  return (
    available.find((item) => {
      const label = String(item.label || '').toLowerCase()
      const key = String(item.key || '').toLowerCase()
      return (
        label === name ||
        label === tail ||
        key === name ||
        key.slice(key.lastIndexOf(':') + 1) === tail
      )
    }) ?? null
  )
}

export function agentFixApi(api: ApiClient) {
  const schedules = agentSchedulesApi(api)
  const path = (agentId: string) => ({ params: { path: { agent_id: agentId } } })
  return {
    runNow: (slug: string, scheduleId: string) => schedules.runNow(slug, scheduleId),
    acknowledge: (scheduleId: string) => schedules.acknowledgeAttention(scheduleId),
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
    decideAccess: (requestId: string, decision: 'approve' | 'decline') =>
      unwrap(
        api.POST('/api/artifacts/access-requests/{request_id}/decision', {
          params: { path: { request_id: requestId } },
          body: { decision },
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

async function settle(client: AgentFixApi, fix: AgentFix): Promise<void> {
  if (!fix.scheduleId) return
  try {
    await client.acknowledge(fix.scheduleId)
  } catch {
    return
  }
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
    const current = await client.approvals(agentId)
    const hit = matchTool(current.available, fix.tool)
    if (!hit) return { resolved: false, follow: fix.href }
    const before = current.approvals
    if (!before.includes(hit.key)) await client.setApprovals(agentId, [...before, hit.key])
    await settle(client, fix)
    return {
      resolved: true,
      message: `Allowed ${hit.label} for ${who(fix)}`,
      runAgain: rerun(client, fix),
      undo: before.includes(hit.key) ? undefined : () => client.setApprovals(agentId, before),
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
