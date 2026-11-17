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
