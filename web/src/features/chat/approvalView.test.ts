import { describe, expect, it } from 'vitest'
import { approvalView } from './approvalView'
import type { ApprovalCard } from './model'

const passwordCard = (command: string): ApprovalCard => ({
  kind: 'approval',
  requestId: 'r1',
  tool: 'mcp__agnes__artifact_password',
  command,
  plan: '',
  preview: {
    kind: 'action',
    tool: 'mcp__agnes__artifact_password',
    headline: 'Link password',
    sentence: [{ text: 'change the link password.' }],
  },
  decision: null,
  sending: false,
})

describe('approvalView password buttons', () => {
  it.each([
    ['bare arguments', '{"artifact_id":"a1","clear":true}'],
    ['native tool call', 'artifact_password({"artifact_id":"a1","clear":true})'],
  ])('offers removal when the call clears the password (%s)', (_, command) => {
    expect(approvalView(passwordCard(command), 'Agnes')).toMatchObject({
      allowLabel: 'Remove password',
      denyLabel: 'Keep password',
    })
  })

  it('offers setting when the call gives a password', () => {
    const command = 'artifact_password({"artifact_id":"a1","password":"x"})'
    expect(approvalView(passwordCard(command), 'Agnes')).toMatchObject({
      allowLabel: 'Set password',
      denyLabel: "Don't set",
    })
  })
})

const plainCard = (tool: string, command: string): ApprovalCard => ({
  kind: 'approval',
  requestId: 'r2',
  tool,
  command,
  plan: '',
  preview: null,
  decision: null,
  sending: false,
})

describe('approvalView in plain words', () => {
  it('asks about the action, not the tool name', () => {
    expect(
      approvalView(plainCard('mcp__crm__crm_update_opportunity', '{"id":"o1"}'), 'Agnes').question,
    ).toBe('Let Agnes update CRM opportunity?')
  })

  it('says what a shell command does and marks deleting as dangerous', () => {
    const remove = approvalView(plainCard('Bash', '{"command":"rm -rf /data/scratch"}'), 'Agnes')
    expect(remove.meaning).toEqual({
      text: 'This deletes files. It cannot be undone.',
      danger: true,
    })
    expect(remove.danger).toBe(true)
    const lookup = approvalView(
      plainCard('Bash', '{"command":"agnes query \\"SELECT 1\\""}'),
      'Agnes',
    )
    expect(lookup.meaning?.danger).toBe(false)
    expect(lookup.danger).toBe(false)
  })
})
