import { describe, expect, it } from 'vitest'
import {
  buildView,
  carryDrafts,
  compose,
  dropKept,
  policyLoss,
  setDraft,
  setMode,
  updateModel,
  viewShape,
} from './actionPolicyModel'
import type { ActionTool } from '../agent-settings/moreApi'
import {
  SPENDING_MESSAGES,
  createRequest,
  parseUsd,
  updateRequest,
  withSpender,
  type Mandate,
} from '../agent-settings/spendingModel'
import { voiceBody, voiceFormOf, voicePending } from './voiceModel'

const mandate: Mandate = {
  id: 'm1',
  agent_id: 'a1',
  amount_usd: '5',
  created_at: '2026-10-01T00:00:00Z',
  expires_at: '2026-11-30T23:59:59Z',
  funding_user_id: 'u1',
  per_purchase_cap_usd: null,
  period: 'none',
  revision: 3,
  revoked_by: null,
  session_id: null,
  status: 'active',
  task: 'Buy weather data',
  spenders: [{ id: 'g1', type: 'group', name: 'Ops', added_at: '', added_by: '' }],
}

describe('spending', () => {
  it('validates a new budget and sends the expiry as the end of that day', () => {
    expect(parseUsd('1.1234567')).toBeNull()
    const form = { amount: '5', period: 'none' as const, expires: '2026-12-01', cap: '', task: '' }
    expect(createRequest(form, 'a1').error).toBe(SPENDING_MESSAGES.task_required)
    expect(createRequest({ ...form, task: 'x' }, 'a1').body).toMatchObject({
      expires_at: '2026-12-01T23:59:59Z',
      session_id: null,
    })
  })
  it('sends only changed fields with the revision, and refuses an edit that changes nothing', () => {
    const same = { amount: '5', cap: '', expires: '2026-11-30', task: 'Buy weather data' }
    expect(updateRequest(same, mandate).error).toBe(SPENDING_MESSAGES.no_changes)
    expect(updateRequest({ ...same, amount: '7' }, mandate).body).toEqual({
      expected_revision: 3,
      amount_usd: '7',
    })
  })
  it('does not add a spender twice', () => {
    expect(withSpender(mandate, 'group', 'G1')).toBeNull()
    expect(withSpender(mandate, 'user', 'a@b.c')).toHaveLength(2)
  })
})

describe('voice', () => {
  it('normalises the phone number and tells a real change from none', () => {
    const settings = {
      agent_id: 'a1',
      enabled: false,
      language_hint: 'auto',
      require_pin: false,
      limits: { max_call_minutes: 10, max_concurrent_calls: 1, monthly_minutes: 100 },
      usage: { active_calls: 0, calls_this_month: 0, minutes_this_month: 0 },
    }
    const form = voiceFormOf(settings)
    expect(voicePending(form, settings)).toBe(false)
    expect(voiceBody({ ...form, number: '+420 (123) 45-6' }).twilio_number).toBe('+420123456')
    expect(voicePending({ ...form, enabled: true }, settings)).toBe(true)
  })
})

describe('action policy', () => {
  const tool: ActionTool = {
    tool_id: 't1',
    name: 'create_issue',
    source_id: 's1',
    source_name: 'Linear',
    mutating: true,
    usable_in_action_mode: true,
    input_schema: {
      properties: {
        priority: { type: 'integer' },
        team: { type: 'string', enum: ['A', 'B'] },
        body: { type: 'object' },
      },
    },
  }
  it('names the tools a new policy would cut off', () => {
    const other: ActionTool = { ...tool, tool_id: 't2', name: 'list_issues', mutating: false }
    const view = buildView({}, [tool, other])
    expect(policyLoss(view, {})).toBeNull()
    const one = { ...view, on: { t1: true } }
    expect(policyLoss(one, {})).toEqual({ keptCount: 1, lostCount: 1, lostNames: ['list_issues'] })
    expect(policyLoss(one, { t1: {} })).toBeNull()
  })
  it('keeps a saved limit the form cannot show and composes typed rules', () => {
    const view = buildView({ t1: { body: { fixed: { a: 1 } } } }, [tool])
    const model = view.models[0]
    expect(model?.kept).toHaveProperty('body')
    const team = model?.args.find((arg) => arg.name === 'team')
    const priority = model?.args.find((arg) => arg.name === 'priority')
    if (!model || !team || !priority) throw new Error('model missing')
    const edited = updateModel(view, 't1', (current) =>
      setDraft(setMode(setMode(current, team, 'fixed'), priority, 'allowed'), 'priority', {
        allowed: ['1', '2'],
      }),
    )
    expect(viewShape(edited)).not.toBe(viewShape(view))
    expect(compose(edited, {}).policy).toEqual({
      t1: { body: { fixed: { a: 1 } }, team: { fixed: 'A' }, priority: { allowed: [1, 2] } },
    })
    const bad = updateModel(edited, 't1', (current) =>
      setDraft(current, 'priority', { allowed: ['x'] }),
    )
    expect(compose(bad, {}).error).toBeTruthy()
    const dropped = updateModel(edited, 't1', (current) => dropKept(current, 'body'))
    expect(carryDrafts(dropped, view, {}).models[0]?.kept).not.toHaveProperty('body')
  })
})
