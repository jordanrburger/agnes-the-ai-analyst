import { describe, expect, it } from 'vitest'
import type { ContractView, EditorField } from '../types'
import { fieldControls, UNCHANGED } from './fields'

const APPROVAL: EditorField = {
  key: 'approval',
  label: 'Approval',
  help: 'Who approves before the action runs.',
  control: 'approval',
  required: false,
  binding_kinds: ['agent', 'person', 'role'],
}

const CONTRACT: ContractView = {
  name: 'slack.post_message',
  title: 'Post to Slack',
  effect: 'write',
  inputs: [],
  destinations: [],
}

const BODY = { call: 'slack.post_message', input: {} }

const CTX = {
  definition: {
    bindings: { checker: { agent: 'reviewer' }, boss: { person: 'boss@example.com' } },
    do: [{ post: BODY }],
  },
  contracts: new Map([[CONTRACT.name, CONTRACT]]),
  problems: () => [],
}

describe('approval control', () => {
  it('writes an agent approval only once its agent binding is picked', () => {
    const [control] = fieldControls(APPROVAL, BODY, CTX)
    const write = (values: Record<string, string>) =>
      control!.write!(
        { 'approval-mode': '', 'approval-agent': '', 'approval-person': '~owner', ...values },
        BODY,
      )
    expect(write({ 'approval-mode': 'agent' })).toBe(UNCHANGED)
    expect(write({ 'approval-mode': 'agent_person' })).toBe(UNCHANGED)
    expect(write({ 'approval-mode': 'agent', 'approval-agent': '$bindings.checker' })).toBe(
      'agent($bindings.checker)',
    )
    expect(write({ 'approval-mode': 'person' })).toBe('person')
    expect(write({ 'approval-mode': 'person', 'approval-person': '$bindings.boss' })).toBe(
      'person($bindings.boss)',
    )
  })
})
