import { describe, expect, it } from 'vitest'
import {
  agentPayload,
  newAgent,
  parseAgent,
  readyBlocker,
  saveErrorText,
  sharingChip,
  sharingSummary,
  sharingTip,
  snapshot,
} from './model'

const sharing = (
  over: Partial<{ groups: string[]; pending: string[]; rejected: string[]; visibility: string }>,
) => ({
  sharing: {
    approval_required: false,
    groups: [],
    pending: [],
    rejected: [],
    rejected_notes: {},
    visibility: 'private',
    ...over,
  },
})

describe('agent builder model', () => {
  it('reads an agent row and round-trips its working copy', () => {
    const agent = parseAgent({
      id: 'ag1',
      slug: 'revenue',
      name: 'Revenue',
      status: 'ready',
      knowledge: ['pkg', 3],
      surfaces: { web: true, slack: 'yes' },
      prompt_binding: { git_path: 'agents/rev.md' },
    })
    expect(agent).toMatchObject({ slug: 'revenue', status: 'ready', knowledge: ['pkg'] })
    expect(agent.surfaces).toEqual({ web: true, slack: false })
    expect(snapshot(agent)).toBe(snapshot(parseAgent({ ...agent, slug: 'renamed' })))
    expect(snapshot(agent)).not.toBe(snapshot({ ...agent, greeting: 'Hey' }))
  })

  it('sends Untitled for an unnamed new agent and never sends a git-bound prompt', () => {
    const fresh = newAgent()
    expect(agentPayload(fresh, { creating: true }).name).toBe('Untitled')
    expect('name' in agentPayload(fresh, { creating: false })).toBe(false)
    const bound = { ...parseAgent({ prompt_binding: { git_path: 'a.md' } }), instructions: 'x' }
    expect('instructions' in agentPayload(bound, { creating: false })).toBe(false)
  })

  it('says what is missing before an agent can be marked ready', () => {
    expect(readyBlocker({ name: '', role: '', instructions: '' })).toBe(
      'Give it a name and say what it does to mark it ready.',
    )
    expect(readyBlocker({ name: '', role: 'r', instructions: '' })).toBe(
      'Give it a name to mark it ready.',
    )
    expect(readyBlocker({ name: 'n', role: '', instructions: ' ' })).toBe(
      'Say what it does, in the role or the instructions, to mark it ready.',
    )
    expect(readyBlocker({ name: 'n', role: '', instructions: 'i' })).toBeNull()
  })

  it('names the item a save was refused over, else the server message', () => {
    const nameOf = () => 'Finance'
    expect(
      saveErrorText(
        { code: 'scope_item_not_accessible', item_id: 'p', item_type: 'data_package' },
        403,
        nameOf,
      ),
    ).toMatch(/^You don’t have access to Finance yourself/)
    expect(saveErrorText({ message: ' Too long ' }, 422, nameOf)).toBe('Too long')
    expect(saveErrorText('slug_taken', 409, nameOf)).toBe('slug_taken')
    expect(saveErrorText(undefined, 500, nameOf)).toBe('HTTP 500')
  })

  it('words sharing the way the Jinja header did', () => {
    expect(sharingChip(undefined)).toBe('Not shared')
    expect(sharingChip(sharing({ visibility: 'workspace' }))).toBe('Everyone')
    expect(sharingChip(sharing({ groups: ['A', 'B'], pending: ['C'] }))).toBe(
      '2 groups, C: waiting for approval',
    )
    expect(sharingSummary(sharing({ groups: ['A'], rejected: ['B', 'C'] }))).toEqual([
      'Shared with A',
      '2 groups declined',
    ])
    expect(sharingTip(sharing({ pending: ['C'] }))).toBe(
      'Only you can use it. Waiting for approval: C.',
    )
  })
})
