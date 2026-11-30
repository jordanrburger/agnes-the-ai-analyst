import { describe, expect, it } from 'vitest'
import {
  activityByAgent,
  finishedRunActivity,
  latestActivity,
  mainSessionByAgent,
  needsYouMark,
  panelSessionFor,
  rowState,
  simpleListOrder,
} from './activity'
import type { AgentIndexRow } from './model'

const agent = (id: string, over: Partial<AgentIndexRow> = {}): AgentIndexRow => ({
  id,
  name: id,
  listed: true,
  status: 'ready',
  asking: 0,
  attention: 0,
  counts: { knowledge: 0, tools: 0, schedules: 0 },
  deletable: true,
  editable: true,
  failed: false,
  ingredients: [],
  is_default: false,
  mine: true,
  ownership: { kind: 'mine', owner_active: true, via_everyone: false, via_groups: [] },
  personal_agent: false,
  running: false,
  stuck: false,
  tools_unavailable: 0,
  voice_enabled: false,
  ...over,
})

const ids = (rows: AgentIndexRow[]) => rows.map((a) => a.id)

describe('simpleListOrder', () => {
  const agnes = agent('agnes', { is_default: true })
  const edited = agent('edited', { updated_at: '2026-11-07T12:00:00Z' })
  const quiet = agent('quiet')
  const talked = agent('talked')

  it('puts Agnes first, then the agent with the newest message or finished run', () => {
    const activity = latestActivity(
      activityByAgent([{ agent_id: 'talked', last_inbound_at: '2026-11-05T00:00:00Z' }]),
      finishedRunActivity(
        new Map([['quiet', [{ status: 'succeeded', finished_at: '2026-11-06T00:00:00Z' }]]]),
      ),
    )
    expect(ids(simpleListOrder(agnes, [talked, edited, quiet], activity, 'Agnes'))).toEqual([
      'agnes',
      'quiet',
      'talked',
      'edited',
    ])
  })

  it('does not move an agent up when only its settings changed', () => {
    const activity = activityByAgent([
      { agent_id: 'talked', last_inbound_at: '2026-11-01T00:00:00Z' },
    ])
    expect(ids(simpleListOrder(agnes, [edited, talked], activity, 'Agnes'))).toEqual([
      'agnes',
      'talked',
      'edited',
    ])
  })

  it('moves an agent that just received a message up under Agnes', () => {
    const before = activityByAgent([
      { agent_id: 'quiet', last_inbound_at: '2026-11-06T00:00:00Z' },
      { agent_id: 'talked', last_inbound_at: null },
    ])
    const after = activityByAgent([
      { agent_id: 'quiet', last_inbound_at: '2026-11-06T00:00:00Z' },
      { agent_id: 'talked', last_inbound_at: '2026-11-07T09:00:00Z' },
    ])
    expect(ids(simpleListOrder(agnes, [talked, quiet], before, 'Agnes'))).toEqual([
      'agnes',
      'quiet',
      'talked',
    ])
    expect(ids(simpleListOrder(agnes, [talked, quiet], after, 'Agnes'))).toEqual([
      'agnes',
      'talked',
      'quiet',
    ])
  })
})

describe('finishedRunActivity', () => {
  it('counts only finished runs, newest per agent', () => {
    const runs = finishedRunActivity(
      new Map([
        [
          'a',
          [
            { status: 'succeeded', finished_at: '2026-11-01T00:00:00Z' },
            { status: 'failed', finished_at: '2026-11-03T00:00:00Z' },
          ],
        ],
        ['b', [{ status: 'running', finished_at: null }, null]],
      ]),
    )
    expect(runs.get('a')).toBe('2026-11-03T00:00:00Z')
    expect(runs.has('b')).toBe(false)
  })
})

describe('rowState', () => {
  it('keeps unread and needs-you as separate states', () => {
    const asking = agent('a', { asking: 1 })
    const read = { agent_id: 'a', agent_post_seq: 2, read_seq: 2 }
    expect(rowState(asking, read)).toMatchObject({ unread: false })
    expect(rowState(asking, read).needsYou?.tone).toBe('needs-you')
    expect(rowState(agent('b'), { agent_id: 'b', agent_post_seq: 3, read_seq: 2 })).toMatchObject({
      unread: true,
      needsYou: null,
    })
  })

  it('shows unread for the main conversation only, which opening the agent clears', () => {
    const topicUnread = { agent_id: 'a', unread: true, agent_post_seq: 1, read_seq: 1 }
    expect(rowState(agent('a'), topicUnread).unread).toBe(false)
    expect(rowState(agent('a'), { agent_id: 'a', agent_post_seq: 0, read_seq: -1 }).unread).toBe(
      true,
    )
  })

  it('previews the last message, marking your own', () => {
    const conversation = {
      agent_id: 'a',
      last_message_preview: 'Sales are up',
      last_message_role: 'user' as const,
    }
    expect(rowState(agent('a'), conversation).preview).toBe('You: Sales are up')
    expect(rowState(agent('a'), { ...conversation, last_message_role: 'assistant' }).preview).toBe(
      'Sales are up',
    )
    expect(rowState(agent('a'), undefined).preview).toBeNull()
  })
})

describe('needsYouMark', () => {
  it('marks only a question or a problem, never a quiet agent or a plain run', () => {
    expect(needsYouMark(agent('a', { asking: 1 }))?.tone).toBe('needs-you')
    expect(needsYouMark(agent('b', { failed: true }))?.tone).toBe('failed')
    expect(needsYouMark(agent('c', { running: true }))).toBeNull()
    expect(needsYouMark(agent('d', { status: 'draft' }))).toBeNull()
  })
})

describe('panelSessionFor', () => {
  const main = mainSessionByAgent([
    { agent_id: 'agnes', session_id: 's-main' },
    { agent_id: 'other', session_id: 's-other' },
  ])

  it('reads Agnes’s main conversation before the chat reports one', () => {
    expect(panelSessionFor('agnes', null, undefined, main)).toBe('s-main')
    expect(panelSessionFor('agnes', { agentId: 'other', sessionId: 's-x' }, undefined, main)).toBe(
      's-main',
    )
  })

  it('prefers what the chat shows, then the session in the address', () => {
    expect(panelSessionFor('agnes', { agentId: 'agnes', sessionId: 's-new' }, 's-url', main)).toBe(
      's-new',
    )
    expect(
      panelSessionFor('agnes', { agentId: 'agnes', sessionId: null }, 's-url', main),
    ).toBeNull()
    expect(panelSessionFor('agnes', null, 's-url', main)).toBe('s-url')
  })

  it('has no session for an agent without a conversation', () => {
    expect(panelSessionFor('new', null, undefined, main)).toBeNull()
  })
})
