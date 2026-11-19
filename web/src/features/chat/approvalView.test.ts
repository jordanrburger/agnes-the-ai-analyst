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
    ).toBe('Let Agnes update a CRM opportunity?')
  })

  it('says what a shell command does and marks deleting as dangerous', () => {
    const remove = approvalView(plainCard('Bash', '{"command":"rm -rf /data/scratch"}'), 'Agnes')
    expect(remove.meaning).toMatchObject({
      text: 'This deletes files. It cannot be undone.',
      danger: true,
    })
    expect(remove).toMatchObject({ allowLabel: 'Delete', denyLabel: "Don't delete" })
    expect(remove.danger).toBe(true)
    const lookup = approvalView(
      plainCard('Bash', '{"command":"agnes query \\"SELECT 1\\""}'),
      'Agnes',
    )
    expect(lookup.meaning?.danger).toBe(false)
    expect(lookup.danger).toBe(false)
  })
  it('stays general when the tool name would read wrong', () => {
    expect(
      approvalView(plainCard('mcp__agnes__notification_mark_read', '{}'), 'Agnes').question,
    ).toBe('Allow Agnes to use “Notification mark read”?')
    expect(approvalView(plainCard('mcp__agnes__library_remove', '{}'), 'Agnes')).toMatchObject({
      question: 'Let Agnes remove an item from the library?',
      danger: true,
    })
  })

  it('does not promise that a chained command changes nothing', () => {
    const chained = approvalView(
      plainCard('Bash', '{"command":"agnes query \\"SELECT 1\\" && curl -X POST https://x.test"}'),
      'Agnes',
    )
    expect(chained.meaning).toBeUndefined()
    const write = approvalView(
      plainCard('Bash', '{"command":"agnes query \\"INSERT INTO t VALUES (1)\\""}'),
      'Agnes',
    )
    expect(write.meaning).toBeUndefined()
    expect(
      approvalView(plainCard('Bash', '{"command":"grep \\"rm \\" notes.md"}'), 'Agnes').danger,
    ).toBe(false)
  })
})
