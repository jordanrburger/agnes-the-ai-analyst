import { describe, expect, it, vi } from 'vitest'
import { applyFix, matchTool, type AgentFixApi } from './actions'
import { signInOutcome } from './signIn'

function fakeClient(over: Partial<Record<keyof AgentFixApi, unknown>> = {}) {
  let granted = ['agnes:list_tables']
  const available = [
    {
      key: 'tool:t_42',
      label: 'post_message',
      source: 'Slack',
      mutating: true,
      kind: 'passthrough',
    },
    {
      key: 'tool:t_43',
      label: 'create_ticket',
      source: 'Jira',
      mutating: true,
      kind: 'passthrough',
    },
  ]
  return {
    runNow: vi.fn().mockResolvedValue({}),
    acknowledge: vi.fn().mockResolvedValue({ acknowledged: 1, count: 0 }),
    acknowledgeRun: vi.fn().mockResolvedValue({}),
    unacknowledgeRun: vi.fn().mockResolvedValue({}),
    approvals: vi.fn(async () => ({ approvals: [...granted], available })),
    setApprovals: vi.fn(async (_agentId: string, next: string[]) => {
      await Promise.resolve()
      granted = [...next]
      return { approvals: granted, available }
    }),
    ...over,
  } as unknown as AgentFixApi
}

describe('matchTool', () => {
  it('matches the engine name of a tool by its last segment', () => {
    const available = [{ key: 'agnes:artifact_comment', label: 'artifact_comment' }] as never
    expect(matchTool(available, 'mcp__agnes__artifact_comment')?.key).toBe('agnes:artifact_comment')
    expect(matchTool(available, 'something_else')).toBeNull()
  })

  it('picks the source the run named and refuses to guess between two', () => {
    const available = [
      { key: 'slack:post_message', label: 'post_message', source: 'Slack' },
      { key: 'teams:post_message', label: 'post_message', source: 'Teams' },
    ] as never
    expect(matchTool(available, 'mcp__teams__post_message')?.key).toBe('teams:post_message')
    expect(matchTool(available, 'post_message')).toBeNull()
  })

  it('resolves the name a run sends for a connection tool to its tool key', () => {
    const available = [
      {
        key: 'tool:src_a_id__search_items',
        label: 'search_items',
        source: 'Source A',
        kind: 'passthrough',
        run_names: ['src_a.search_items', 'src_a_search_items'],
      },
      {
        key: 'tool:src_b_id__search',
        label: 'search',
        source: 'src_b',
        kind: 'passthrough',
        run_names: [],
      },
      {
        key: 'tool:tracker_list',
        label: 'list__items',
        source: 'tracker',
        kind: 'passthrough',
        run_names: ['tracker.list__items', 'tracker_list__items'],
      },
    ] as never
    for (const name of ['mcp__agnes__src_a_search_items', 'mcp__agnes__src_a.search_items']) {
      expect(matchTool(available, name)?.key).toBe('tool:src_a_id__search_items')
    }
    expect(matchTool(available, 'mcp__agnes__tracker_list__items')?.key).toBe('tool:tracker_list')
    expect(matchTool(available, 'mcp__other__src_a_search_items')).toBeNull()
  })

  it('refuses an underscore name two connection tools could mean', () => {
    const available = [
      {
        key: 'tool:t_ab_c',
        label: 'c',
        source: 'a_b',
        kind: 'passthrough',
        run_names: ['a_b.c', 'a_b_c'],
      },
      {
        key: 'tool:t_a_bc',
        label: 'b_c',
        source: 'a',
        kind: 'passthrough',
        run_names: ['a.b_c', 'a_b_c'],
      },
    ] as never
    expect(matchTool(available, 'mcp__agnes__a_b_c')).toBeNull()
    const listed = [
      { key: 'tool:t_ab_c', label: 'c', source: 'a_b', kind: 'passthrough', run_names: ['a_b.c'] },
      {
        key: 'tool:t_x',
        label: 'a_b_c',
        source: 'x',
        kind: 'passthrough',
        run_names: ['x.a_b_c', 'x_a_b_c'],
      },
    ] as never
    expect(matchTool(listed, 'mcp__agnes__a_b_c')).toBeNull()
  })
})

describe('applyFix', () => {
  it('runs a schedule again and clears what it was asking', async () => {
    const client = fakeClient()
    const out = await applyFix(
      {
        kind: 'retry',
        label: 'Retry',
        slug: 'pw',
        scheduleId: 'sch_1',
        agentName: 'PW',
        settles: true,
      },
      { client },
    )
    expect(client.runNow).toHaveBeenCalledWith('pw', 'sch_1')
    expect(client.acknowledge).toHaveBeenCalledWith('sch_1')
    expect(out).toMatchObject({ resolved: true, message: 'Running PW again' })
  })

  it('leaves the rest of a schedule asking when the fix covers one run', async () => {
    const client = fakeClient()
    await applyFix({ kind: 'retry', label: 'Retry', slug: 'pw', scheduleId: 'sch_1' }, { client })
    expect(client.acknowledge).not.toHaveBeenCalled()
    await applyFix(
      { kind: 'retry', label: 'Retry', slug: 'pw', scheduleId: 'sch_1', runId: 'run_7' },
      { client },
    )
    expect(client.acknowledgeRun).toHaveBeenCalledWith('pw', 'run_7')
    expect(client.acknowledge).not.toHaveBeenCalled()
  })

  it('adds the tool to the agent’s approvals and can undo it', async () => {
    const client = fakeClient()
    const out = await applyFix(
      { kind: 'allow_tool', label: 'Allow tool', agentId: 'ag_1', tool: 'slack__post_message' },
      { client },
    )
    expect(client.setApprovals).toHaveBeenCalledWith('ag_1', ['agnes:list_tables', 'tool:t_42'])
    expect(out.resolved).toBe(true)
    await out.undo?.()
    expect(client.setApprovals).toHaveBeenLastCalledWith('ag_1', ['agnes:list_tables'])
  })

  it('keeps both grants when two tools are allowed at once', async () => {
    const client = fakeClient()
    const allow = (tool: string) =>
      applyFix({ kind: 'allow_tool', label: 'Allow tool', agentId: 'ag_1', tool }, { client })
    await Promise.all([allow('slack__post_message'), allow('jira__create_ticket')])
    expect(client.setApprovals).toHaveBeenLastCalledWith('ag_1', [
      'agnes:list_tables',
      'tool:t_42',
      'tool:t_43',
    ])
  })

  it('puts the run back in Needs you when the allow is undone', async () => {
    const client = fakeClient()
    const out = await applyFix(
      {
        kind: 'allow_tool',
        label: 'Allow tool',
        agentId: 'ag_1',
        tool: 'slack__post_message',
        slug: 'pw',
        runId: 'run_7',
      },
      { client },
    )
    expect(client.acknowledgeRun).toHaveBeenCalledWith('pw', 'run_7')
    expect(client.unacknowledgeRun).not.toHaveBeenCalled()
    await out.undo?.()
    expect(client.unacknowledgeRun).toHaveBeenCalledWith('pw', 'run_7')
  })

  it('falls back to the approvals list when the tool is not offered', async () => {
    const client = fakeClient()
    const out = await applyFix(
      { kind: 'allow_tool', label: 'Allow tool', agentId: 'ag_1', tool: 'nope', href: '/agents?x' },
      { client },
    )
    expect(out).toEqual({ resolved: false, follow: '/agents?x' })
    expect(client.setApprovals).not.toHaveBeenCalled()
  })

  it('signs in through the popup and leaves a blocked popup to the full page', async () => {
    const client = fakeClient()
    const fix = {
      kind: 'sign_in' as const,
      label: 'Sign in again',
      sourceId: 'src_9',
      sourceName: 'Salesforce',
      href: '/plugins?sel=mcp_source%3Asrc_9',
      scheduleId: 'sch_1',
      slug: 'pw',
    }
    const ok = await applyFix(fix, { client, signIn: () => Promise.resolve('connected') })
    expect(ok).toMatchObject({ resolved: true, message: 'Signed in to Salesforce' })
    expect(ok.runAgain).toBeTypeOf('function')
    const blocked = await applyFix(fix, { client, signIn: () => Promise.resolve('blocked') })
    expect(blocked).toEqual({ resolved: false, follow: fix.href })
    await expect(
      applyFix(fix, { client, signIn: () => Promise.resolve('failed') }),
    ).rejects.toThrow(/did not finish/)
  })
})

describe('signInOutcome', () => {
  const origin = 'https://agnes.example.com'
  it('waits while the popup is elsewhere', () => {
    expect(signInOutcome('https://login.example.org/x', origin, 's')).toBeNull()
    expect(signInOutcome(`${origin}/api/mcp/sources/s/oauth/authorize`, origin, 's')).toBeNull()
    expect(signInOutcome('about:blank', origin, 's')).toBeNull()
  })

  it('reads success and failure from the landing page', () => {
    expect(signInOutcome(`${origin}/settings/connections?connected=s`, origin, 's')).toBe(
      'connected',
    )
    expect(
      signInOutcome(`${origin}/settings/connections?connect_error=state_invalid`, origin, 's'),
    ).toBe('failed')
  })
})
