import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import { createElement, type ReactNode } from 'react'
import { describe, expect, it } from 'vitest'
import { useAutonomy } from './useAutonomy'

const policy = {
  allowed_templates: [],
  allowed_egress_hosts: [],
  max_turns_ceiling: 50,
  tool_timeout_s_ceiling: 600,
  run_budget_usd_ceiling: 10,
  max_run_minutes_ceiling: 60,
}

function fakeApi(server: Record<string, unknown>) {
  const base = { id: 'a1', owner_user_id: 'u1', model: 'm' }
  const ok = (data: unknown) =>
    Promise.resolve({ data, response: { ok: true, status: 200 } as Response })
  const reads: Record<string, unknown> = {
    '/api/v1/agents/{slug}/triggers': { data: [] },
    '/api/v1/agents/{agent_id}/credentials': { data: [] },
    '/api/v1/agents/{slug}/runs': { data: [], has_more: false, next_cursor: null },
    '/api/mcp/passthrough/tools': [],
    '/api/v1/agents/{agent_id}/tool-approvals': { approvals: [], available: [] },
    '/api/v1/agents/{agent_id}/execution-profile': { profile: null, effective: null, policy },
  }
  return {
    GET: (path: string) =>
      path === '/api/v1/agents/{agent_id}' ? ok({ ...base, ...server }) : ok(reads[path]),
    PUT: (path: string, init: { body: Record<string, unknown> }) => {
      if (path !== '/api/v1/agents/{agent_id}') return ok(reads[path])
      Object.assign(server, init.body)
      return ok({ ...base, ...server })
    },
  }
}

describe('useAutonomy', () => {
  it('keeps the runtime and the answer review when one Save changes both', async () => {
    const server: Record<string, unknown> = { runtime: 'sandbox', run_review: 'off' }
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false, staleTime: 5000 } },
    })
    const wrapper = ({ children }: { children: ReactNode }) =>
      createElement(QueryClientProvider, { client }, children)
    const hook = renderHook(() => useAutonomy(fakeApi(server) as never, { id: 'a1', slug: 'a' }), {
      wrapper,
    })
    await waitFor(() => expect(hook.result.current.execution.form).toBeTruthy())
    await waitFor(() => expect(hook.result.current.facts.data).toBeDefined())

    act(() =>
      hook.result.current.execution.setForm({
        ...hook.result.current.execution.form!,
        runtime: 'tools',
        runReview: 'always',
      }),
    )
    await act(async () => {
      await hook.result.current.commit()
    })

    expect(server).toEqual({ runtime: 'tools', run_review: 'always' })
    expect(hook.result.current.facts.data).toMatchObject({ runtime: 'tools', runReview: 'always' })
    expect(hook.result.current.execution.form).toMatchObject({
      runtime: 'tools',
      runReview: 'always',
    })
  })
})
