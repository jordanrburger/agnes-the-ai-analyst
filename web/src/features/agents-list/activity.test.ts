import { describe, expect, it } from 'vitest'
import {
  activityByAgent,
  latestActivity,
  mainSessionByAgent,
  needsYouMark,
  panelSessionFor,
  simpleListOrder,
} from './activity'
import type { AgentIndexRow } from './model'

const agent = (id: string, over: Partial<AgentIndexRow> = {}): AgentIndexRow => ({
  id,
  name: id,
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
  const agnes = agent('agnes', { is_default: true, updated_at: '2026-01-01T00:00:00Z' })
  const old = agent('old', { updated_at: '2026-11-01T00:00:00Z' })
  const quiet = agent('quiet', { updated_at: '2026-11-03T00:00:00Z' })
  const talked = agent('talked', { updated_at: '2026-10-01T00:00:00Z' })

  it('puts Agnes first, then the most recently active agent', () => {
    const activity = activityByAgent([
      { agent_id: 'talked', last_message_at: '2026-11-05T00:00:00Z' },
    ])
    expect(ids(simpleListOrder(agnes, [old, quiet, talked], activity, 'Agnes'))).toEqual([
      'agnes',
      'talked',
      'quiet',
      'old',
    ])
  })

  it('moves an agent that just received work up under Agnes', () => {
    const before = activityByAgent([
      { agent_id: 'quiet', last_message_at: '2026-11-06T00:00:00Z' },
      { agent_id: 'old', last_message_at: null },
    ])
    const after = activityByAgent([
      { agent_id: 'quiet', last_message_at: '2026-11-06T00:00:00Z' },
      { agent_id: 'old', last_message_at: '2026-11-07T09:00:00Z' },
    ])
    expect(ids(simpleListOrder(agnes, [old, quiet], before, 'Agnes'))).toEqual([
      'agnes',
      'quiet',
      'old',
    ])
    expect(ids(simpleListOrder(agnes, [old, quiet], after, 'Agnes'))).toEqual([
      'agnes',
      'old',
      'quiet',
    ])
  })
})

describe('latestActivity', () => {
  it('keeps the newest of a message and a run for each agent', () => {
    const merged = latestActivity(
      activityByAgent([{ agent_id: 'a', last_message_at: '2026-11-01T00:00:00Z' }]),
      new Map([
        ['a', '2026-11-02T00:00:00Z'],
        ['b', '2026-10-01T00:00:00Z'],
      ]),
    )
    expect(merged.get('a')).toBe('2026-11-02T00:00:00Z')
    expect(merged.get('b')).toBe('2026-10-01T00:00:00Z')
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
