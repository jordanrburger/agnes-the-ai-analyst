import { describe, expect, it } from 'vitest'
import { applyFacets } from '../../patterns/facets'
import {
  AGENT_FACETS,
  agentProblem,
  agentStatus,
  agentStatusLabel,
  answerHref,
  copyMadeWords,
  arrangeAgents,
  groupAgents,
  inView,
  needsYou,
  rowStatus,
  orderAgents,
  shareMarker,
  type AgentIndexRow,
} from './model'

const base = {
  attention: 0,
  asking: 0,
  failed: false,
  running: false,
  status: 'ready',
  ownership: { kind: 'mine', owner_active: true },
} as unknown as AgentIndexRow

const row = (o: Partial<AgentIndexRow>) => ({ ...base, ...o }) as AgentIndexRow

describe('agentStatus', () => {
  it('ranks needs you, then failed, then running, then ready', () => {
    expect(agentStatus(row({ attention: 2, asking: 1, failed: true, running: true })).label).toBe(
      'Needs you',
    )
    expect(agentStatus(row({ failed: true, running: true })).label).toBe('Failed')
    expect(agentStatus(row({ running: true })).label).toBe('Running')
    expect(agentStatus(row({})).label).toBe('Ready')
  })

  it('says unavailable and draft below a live problem', () => {
    const gone = { kind: 'shared', owner_active: false } as AgentIndexRow['ownership']
    expect(agentStatus(row({ ownership: gone })).key).toBe('paused')
    expect(agentStatus(row({ ownership: gone, failed: true })).key).toBe('failed')
    expect(agentStatus(row({ status: 'draft' })).key).toBe('draft')
  })
})

describe('shareMarker', () => {
  const sharing = (pending: string[], rejected: string[]) =>
    ({
      visibility: 'shared',
      groups: [],
      pending,
      rejected,
      rejected_notes: {},
      approval_required: false,
    }) as AgentIndexRow['sharing']

  it('tells the owner a share waits or was declined, declined first, and never a recipient', () => {
    expect(shareMarker(row({ sharing: sharing(['EMEA'], []) }))).toEqual({
      tone: 'waiting',
      label: 'Waiting for approval: EMEA',
    })
    expect(shareMarker(row({ sharing: sharing(['EMEA'], ['Sales']) }))?.tone).toBe('declined')
    const recipient = { kind: 'shared', owner_active: true } as AgentIndexRow['ownership']
    expect(shareMarker(row({ ownership: recipient, sharing: sharing(['EMEA'], []) }))).toBeNull()
    expect(shareMarker(row({}))).toBeNull()
  })
})

describe('one state per agent, wherever it is shown', () => {
  it('says Failed, not Needs you, when the only thing waiting is a failed run', () => {
    const churn = row({ attention: 1, failed: true })
    expect(rowStatus(churn)).toEqual({ tone: 'failed', label: 'Failed' })
    expect(agentProblem(churn)).toEqual({ tone: 'failed', label: 'Failed' })
    expect(agentStatusLabel(churn)).toBe('Failed')
  })

  it('puts a question before a failed run, and counts the questions', () => {
    const both = row({ attention: 3, asking: 2, failed: true })
    expect(rowStatus(both)).toEqual({ tone: 'needs-you', label: '2 need you' })
    expect(agentProblem(both)).toEqual(rowStatus(both))
  })

  it('tells a run going too long from one still running', () => {
    const stuck = row({ attention: 1, running: true, stuck: true })
    expect(rowStatus(stuck)).toEqual({ tone: 'stuck', label: 'Running too long' })
    expect(agentProblem(stuck)).toEqual(rowStatus(stuck))
    const running = row({ running: true })
    expect(rowStatus(running)).toEqual({ tone: 'running', label: 'Running' })
    expect(agentProblem(running)).toBeNull()
    expect(agentStatusLabel(row({ asking: 1, attention: 2, running: true, stuck: true }))).toBe(
      'Needs you · Running too long',
    )
  })

  it('counts agents the same way on the Needs you view and in the Status filter, including a run you started yourself', () => {
    const rows = [
      row({ id: 'asks', attention: 2, asking: 2 }),
      row({ id: 'fails', attention: 1, failed: true }),
      row({ id: 'stuck', attention: 1, running: true, stuck: true }),
      row({ id: 'running', running: true }),
      row({ id: 'run-now', failed: true }),
      row({ id: 'quiet' }),
    ]
    const view = rows.filter((a) => inView(a, 'needs_you', new Set()))
    const filtered = applyFacets(rows, AGENT_FACETS, { status: ['Needs you'] })
    expect(view.map((a) => a.id)).toEqual(['asks', 'fails', 'stuck', 'run-now'])
    expect(filtered.map((a) => a.id)).toEqual(view.map((a) => a.id))
    expect(rows.filter(needsYou)).toHaveLength(4)
    expect(applyFacets(rows, AGENT_FACETS, { status: ['Failed'] }).map((a) => a.id)).toEqual([
      'fails',
      'run-now',
    ])
  })
})

describe('answerHref', () => {
  it('always starts a new chat with the agent that quotes the question and links to the run', () => {
    const href = answerHref({ slug: 'close & co' }, 'Include "R&D"?', {
      schedule: 'Friday close',
      runUrl: 'https://agnes.example.com/agents?open=a1&schedule=s1',
    })!
    const url = new URL(href, 'http://x')
    expect(url.pathname).toBe('/chat')
    expect(url.searchParams.get('session')).toBeNull()
    expect(url.searchParams.get('agent')).toBe('close & co')
    expect(url.searchParams.get('q')).toBe(
      'You asked me in “Friday close”: “Include "R&D"?”\nThe run: https://agnes.example.com/agents?open=a1&schedule=s1\n\nMy answer: ',
    )
    expect(href).not.toContain('"')
    expect(href.split('&')).toHaveLength(2)
  })

  it('opens a plain chat without a question, and nothing without a slug', () => {
    expect(answerHref({ slug: 'close' }, null)).toBe('/chat?agent=close')
    expect(answerHref({ slug: null }, 'Which?')).toBeNull()
  })
})

describe('agentStatus avatar', () => {
  it('wears an amber badge only when something waits on you, red for failed, still working when too long', () => {
    expect(agentStatus(row({ stuck: true, running: true })).avatar).toBe('working')
    expect(agentStatus(row({ attention: 1, asking: 1 })).avatar).toBe('attention')
    expect(agentStatus(row({ failed: true })).avatar).toBe('error')
    expect(agentStatus(row({ running: true })).avatar).toBe('working')
    expect(agentStatus(row({})).avatar).toBe('idle')
  })
})

describe('agentStatus for an agent shared with you', () => {
  it('never shows the owner’s schedule health, only Ready', () => {
    const shared = { kind: 'shared', owner_active: true } as AgentIndexRow['ownership']
    expect(agentStatus(row({ mine: false, ownership: shared })).label).toBe('Ready')
  })
})

describe('agentStatus for a run that is going too long', () => {
  it('says Running too long for the agent’s own stuck run, below Needs you and Failed', () => {
    expect(agentStatus(row({ running: true, stuck: true })).label).toBe('Running too long')
    expect(agentStatus(row({ running: true, stuck: true, failed: true })).label).toBe('Failed')
    expect(agentStatus(row({ running: true, stuck: true, attention: 2, asking: 1 })).label).toBe(
      'Needs you',
    )
  })
})

describe('the list order and views', () => {
  const named = (id: string, updated: string, extra: Partial<AgentIndexRow> = {}) =>
    row({ id, name: id, updated_at: updated, ...extra } as Partial<AgentIndexRow>)

  it('orders by recency or by name', () => {
    const rows = [named('b', '2026-10-02'), named('a', '2026-10-01')]
    expect(orderAgents(rows, 'recent').map((a) => a.id)).toEqual(['b', 'a'])
    expect(orderAgents(rows, 'name').map((a) => a.id)).toEqual(['a', 'b'])
  })

  it('puts every agent whose word is a problem in Needs you, and nothing calm', () => {
    const none = new Set<string>()
    expect(inView(row({ attention: 2, asking: 2 }), 'needs_you', none)).toBe(true)
    expect(inView(row({ attention: 1, failed: true }), 'needs_you', none)).toBe(true)
    expect(inView(row({ attention: 1, running: true, stuck: true }), 'needs_you', none)).toBe(true)
    expect(inView(row({ running: true }), 'needs_you', none)).toBe(false)
    expect(inView(row({}), 'needs_you', none)).toBe(false)
  })

  it('lists what needs you, failed and running, then the rest, then drafts', () => {
    const rows = orderAgents(
      [
        named('draft', '2026-10-05', { status: 'draft' }),
        named('quiet', '2026-10-04'),
        named('running', '2026-10-03', { running: true }),
        named('failed', '2026-10-02', { failed: true }),
        named('asks', '2026-10-01', { attention: 1, asking: 1 }),
      ],
      'name',
    )
    expect(arrangeAgents(rows, true, 'status').map((a) => a.id)).toEqual([
      'asks',
      'failed',
      'running',
      'quiet',
      'draft',
    ])
    expect(arrangeAgents(rows, false, 'status').map((a) => a.id)).not.toContain('draft')
  })

  it('lists by name by default, the default agent first and drafts last, whatever needs you', () => {
    const rows = orderAgents(
      [
        named('draft', '2026-10-05', { status: 'draft' }),
        named('quiet', '2026-10-04'),
        named('asks', '2026-10-01', { attention: 1, asking: 1 }),
        named('agnes', '2020-01-01', { is_default: true }),
      ],
      'name',
    )
    expect(arrangeAgents(rows).map((a) => a.id)).toEqual(['agnes', 'asks', 'quiet', 'draft'])
  })

  it('orders Last edited by recency alone, drafts and urgency included', () => {
    const rows = orderAgents(
      [
        named('old-failed', '2026-10-01', { failed: true }),
        named('new-draft', '2026-10-05', { status: 'draft' }),
        named('mid', '2026-10-03'),
      ],
      'recent',
    )
    expect(arrangeAgents(rows, true, 'recent').map((a) => a.id)).toEqual([
      'new-draft',
      'mid',
      'old-failed',
    ])
  })

  it('orders Created by when each agent was first saved, newest first, drafts included', () => {
    const rows = orderAgents(
      [
        named('edited-today', '2026-12-03', { created_at: '2026-01-01' }),
        named('new-draft', '2026-10-05', { status: 'draft', created_at: '2026-11-30' }),
        named('no-date', '2026-12-01', { created_at: null }),
        named('mid', '2026-10-03', { created_at: '2026-06-01' }),
      ],
      'created',
    )
    expect(arrangeAgents(rows, true, 'created').map((a) => a.id)).toEqual([
      'new-draft',
      'mid',
      'edited-today',
      'no-date',
    ])
  })

  it('groups by status alone, with drafts last and someone else’s unpublished agent among them', () => {
    const shared = { kind: 'shared', owner_active: true } as AgentIndexRow['ownership']
    const gone = { kind: 'shared', owner_active: false } as AgentIndexRow['ownership']
    const groups = groupAgents(
      [
        named('theirs-draft', '1', { status: 'draft', mine: false, ownership: shared }),
        named('quiet', '1'),
        named('quiet-shared', '1', { mine: false, ownership: shared }),
        named('running', '1', { running: true }),
        named('stuck', '1', { running: true, stuck: true }),
        named('failed', '1', { failed: true }),
        named('asks', '1', { attention: 1, asking: 1 }),
        named('gone', '1', { mine: false, ownership: gone }),
      ],
      'stage',
    )!
    expect(groups.map((g) => [g.label, g.rows.map((a) => a.id)])).toEqual([
      ['Needs you', ['asks']],
      ['Failed', ['failed']],
      ['Running too long', ['stuck']],
      ['Running', ['running']],
      ['Unavailable', ['gone']],
      ['', ['quiet', 'quiet-shared']],
      ['Drafts', ['theirs-draft']],
    ])
  })
})

describe('copyMadeWords', () => {
  const copy = { id: 'c1', slug: 'c', name: 'Pipeline digest (copy)', status: 'ready' }

  it('names the copy and nothing else when everything came along', () => {
    expect(copyMadeWords({ ...copy, dropped_items: 0, dropped: [] })).toEqual({
      text: 'Made your own copy, “Pipeline digest (copy)”.',
      leftOut: false,
    })
  })

  it('says what kind of thing was left out and what to do about it', () => {
    expect(
      copyMadeWords({
        ...copy,
        dropped_items: 4,
        dropped: [
          { type: 'data_package', count: 1 },
          { type: 'connection', count: 2 },
          { type: 'missing', count: 1 },
        ],
      }).text,
    ).toBe(
      'Made your own copy, “Pipeline digest (copy)”. Left out: one data package you can’t access, 2 connections you can’t access and one attached item that no longer exists. Add your own data with Add in its Works with.',
    )
  })

  it('falls back to the count from a server that does not say the kind', () => {
    expect(copyMadeWords({ ...copy, dropped_items: 2 }).text).toBe(
      'Made your own copy, “Pipeline digest (copy)”. Left out: 2 attached items you can’t access. Add your own data with Add in its Works with.',
    )
  })
})
