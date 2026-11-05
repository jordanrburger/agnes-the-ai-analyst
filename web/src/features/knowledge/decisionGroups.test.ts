import { describe, expect, it } from 'vitest'
import type { DecisionRequest } from '../decisions/requests'
import type { Decision } from '../decisions/types'
import {
  DECISION_GROUPINGS,
  NEEDS_MY_ACTION,
  decisionFacets,
  foldedFor,
  fromDecision,
  fromRequest,
  decisionNeedsYou,
  metaLine,
  requestNeedsYou,
  requestMark,
  showRowStatus,
} from './decisionGroups'

const decision = (over: Partial<Decision>): Decision =>
  ({
    id: 'd1',
    title: 'Fiscal year starts 1 February',
    statement: 'Plans use a February fiscal year.',
    binding: true,
    status: 'active',
    can_confirm: false,
    decided_at: '2026-10-03T09:00:00Z',
    decided_by_name: 'Olga Petrova',
    decided_by_user_id: 'u-olga',
    domain_name: 'Finance',
    ...over,
  }) as Decision

const request = (over: Partial<DecisionRequest>): DecisionRequest =>
  ({
    id: 'r1',
    question: 'Who approves discounts?',
    status: 'open',
    votes: 3,
    domain_name: null,
    requested_at: '2026-10-05T09:00:00Z',
    decided_at: null,
    can_decide: false,
    requested_by: 'u-nora',
    decider_names: [],
    decider_ids: ['u-dana'],
    ...over,
  }) as DecisionRequest

describe('decision rows', () => {
  it('marks agreed rows ready, waiting rows info, and history rows with their status', () => {
    expect(fromDecision(decision({})).mark).toEqual({ tone: 'ready', label: 'Agreed' })
    const waiting = fromDecision(decision({ binding: false, status: 'pending' }))
    expect(waiting.mark?.tone).toBe('waiting')
    expect(waiting.mark?.label).toMatch(/^Waiting/)
    expect(waiting.state).toBe('In progress')
    expect(fromDecision(decision({ binding: false, status: 'retired' })).mark?.label).toBe(
      'Retired',
    )
    expect(fromDecision(decision({ binding: false, status: 'superseded' })).mark?.label).toBe(
      'Replaced',
    )
    const mine = fromDecision(
      decision({ binding: false, status: 'pending', can_confirm: true }),
      'u-olga',
    )
    expect(mine.mark?.tone).toBe('needs-you')
    expect(mine.mark?.label).toMatch(/^Waiting on you/)
    expect(fromRequest(request({ can_decide: true }), 'u-dana').mark?.label).toMatch(
      /^Waiting on you/,
    )
    expect(fromRequest(request({})).mark?.tone).toBe('waiting')
    expect(fromRequest(request({ status: 'declined' })).state).toBe('History')
    expect(fromRequest(request({ status: 'declined' })).mark?.label).toBe('Declined')
  })

  it('reads area first on every row, then what it is about', () => {
    expect(metaLine(fromRequest(request({})))).toBe('3 people asked')
    expect(metaLine(fromRequest(request({ domain_name: 'Sales' })))).toBe('Sales · 3 people asked')
    expect(metaLine(fromRequest(request({ votes: 1 })))).toBe('1 person asked')
    expect(metaLine(fromRequest(request({ status: 'draft' })))).toBe('Draft, only you can see it')
    expect(metaLine(fromDecision(decision({})))).toBe('Finance · Plans use a February fiscal year.')
    expect(metaLine(fromDecision(decision({ domain_name: null })))).toBe(
      'Plans use a February fiscal year.',
    )
  })

  it('names who a pending request waits on in the long form', () => {
    expect(
      requestMark(request({ decider_names: ['Dana Novak'] }) as DecisionRequest, true).label,
    ).toBe('Waiting on Dana Novak to decide')
    expect(
      requestMark(
        request({ decider_names: ['A', 'B', 'C'], domain_name: 'Sales' }) as DecisionRequest,
        true,
      ).label,
    ).toBe('Waiting for the Sales deciders')
    expect(
      requestMark(request({ can_decide: true }) as DecisionRequest, true, 'u-dana').label,
    ).toBe('Waiting on you to decide')
  })

  it('shows the status badge in a status-grouped list only when it adds something', () => {
    const agreed = fromDecision(decision({}))
    const history = fromDecision(decision({ binding: false, status: 'retired' }))
    const mine = fromDecision(
      decision({ binding: false, status: 'pending', can_confirm: true }),
      'u-olga',
    )
    const waiting = fromDecision(decision({ binding: false, status: 'pending' }))
    expect([agreed, history, mine, waiting].map((r) => showRowStatus(r, true))).toEqual([
      false,
      true,
      true,
      false,
    ])
    expect(showRowStatus(agreed, false)).toBe(true)
  })

  it('pins what waits for the viewer above the status groups', () => {
    const status = DECISION_GROUPINGS.find((g) => g.id === 'status')!
    const mine = fromDecision(
      decision({ binding: false, status: 'pending', can_confirm: true }),
      'u-olga',
    )
    expect(DECISION_GROUPINGS[0]!.id).toBe('status')
    expect(status.groupOf!(mine)).toBe('Needs you')
    expect(status.groupOf!(fromDecision(decision({})))).toBe('Agreed')
    expect(status.order).toEqual(['Needs you', 'Your requests', 'Agreed', 'In progress', 'History'])
  })

  it('does not treat an admin as a decider of an area that has its own deciders', () => {
    const admin = request({ can_decide: true, decider_ids: ['u-dana'], unowned: false } as never)
    expect(requestNeedsYou(admin, 'u-admin')).toBe(false)
    expect(fromRequest(admin, 'u-admin').needsAction).toBe(false)
    expect(fromRequest(admin, 'u-admin').mark?.label).toMatch(/^Waiting/)
    const fallback = request({ can_decide: true, decider_ids: [], unowned: true } as never)
    expect(requestNeedsYou(fallback, 'u-admin')).toBe(true)
    const stranger = decision({ binding: false, status: 'pending', can_confirm: true })
    expect(decisionNeedsYou(stranger, 'u-admin')).toBe(false)
    expect(decisionNeedsYou(stranger, 'u-olga')).toBe(true)
  })

  it('lists the viewer’s own open requests right after Needs you', () => {
    const status = DECISION_GROUPINGS.find((g) => g.id === 'status')!
    const mine = fromRequest(request({ requested_by: 'u-pat' }), 'u-pat')
    expect(status.groupOf!(mine)).toBe('Your requests')
    expect(status.groupOf!(fromRequest(request({}), 'u-pat'))).toBe('In progress')
  })

  it('groups by area, with organization-wide for decisions without one', () => {
    const area = DECISION_GROUPINGS.find((g) => g.id === 'area')!
    expect(area.groupOf!(fromDecision(decision({})))).toBe('Finance')
    expect(area.groupOf!(fromRequest(request({})))).toBe('Organization-wide')
  })

  it('offers Needs my action only when a row waits for the viewer', () => {
    const quiet = [fromDecision(decision({})), fromRequest(request({}))]
    expect(decisionFacets(quiet).map((f) => f.key)).not.toContain('action')
    const mine = [
      fromDecision(decision({ binding: false, status: 'pending', can_confirm: true }), 'u-olga'),
      fromRequest(request({ can_decide: true }), 'u-dana'),
      ...quiet,
    ]
    const facet = decisionFacets(mine).find((f) => f.key === 'action')!
    expect(facet.label).toBe(NEEDS_MY_ACTION)
    expect(mine.filter((row) => facet.values(row).length > 0)).toHaveLength(2)
  })

  it('opens the first group that has rows when nothing is agreed yet', () => {
    const folded = new Set(['status:In progress', 'status:History'])
    const rows = [fromRequest(request({}))]
    expect(foldedFor(rows, folded).has('status:In progress')).toBe(false)
    expect(foldedFor([fromDecision(decision({}))], folded)).toBe(folded)
  })
})
