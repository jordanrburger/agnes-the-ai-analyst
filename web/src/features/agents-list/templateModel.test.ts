import { describe, expect, it } from 'vitest'
import { ownTemplateState, shownSections } from './TemplatesList'
import {
  changedFields,
  draftOf,
  readableInstructions,
  sharingWords,
  suggestedSections,
  templateByline,
  templateRowMeta,
  templateShareMarker,
  updateFromAgentReason,
  type AgentTemplateDetail,
  type AgentTemplateItem,
  type AgentTemplateSection,
} from './templateModel'

const item = (over: Partial<AgentTemplateItem>): AgentTemplateItem => ({
  id: 'x',
  name: 'Close check',
  description: null,
  owner_name: 'Dana Novak',
  access: 'private',
  used_count: 0,
  ...over,
})

describe('template row meta', () => {
  it('says who it is from, and prefers how many use it', () => {
    expect(templateRowMeta(item({}), 'team')).toBe('Dana Novak')
    expect(templateRowMeta(item({}), 'mine')).toBe('You')
    expect(templateRowMeta(item({ access: 'builtin', owner_name: null }), 'builtin')).toBeNull()
    expect(templateRowMeta(item({ used_count: 4 }), 'team')).toBe('Used by 4')
  })

  it('names the maker on the template page', () => {
    expect(templateByline(item({ used_count: 2 }), 'team', 'Agnes')).toBe(
      'Made by Dana Novak · Used by 2',
    )
    expect(templateByline(item({}), 'mine', 'Agnes')).toBe('Made by you')
    expect(templateByline(item({}), 'builtin', 'Agnes')).toBe('From Agnes')
  })
})

describe('template sharing words', () => {
  it('reads from one place: groups, everyone, waiting, private', () => {
    expect(sharingWords(item({ access: 'groups', shared_with: ['Sales Ops'] }))).toBe('Sales Ops')
    expect(sharingWords(item({ access: 'everyone' }))).toBe('Everyone')
    expect(sharingWords(item({ access: 'in_review', waiting_for: ['Finance'] }))).toBe(
      'Waiting for approval',
    )
    expect(sharingWords(item({}))).toBe('Private')
  })
})

describe('template view filtering', () => {
  const sections: AgentTemplateSection[] = [
    { key: 'team', templates: [item({ id: 't', name: 'Pipeline', category: 'Sales' })] },
    { key: 'mine', templates: [item({ id: 'm', name: 'Close', category: 'Finance' })] },
    { key: 'builtin', templates: [item({ id: 'b', name: 'Brief', category: 'Finance' })] },
  ]

  it('puts yours first and narrows by category and words', () => {
    expect(shownSections(sections, '', []).map((s) => s.key)).toEqual(['mine', 'team', 'builtin'])
    expect(shownSections(sections, '', ['Finance']).map((s) => s.key)).toEqual(['mine', 'builtin'])
    expect(shownSections(sections, 'brief', ['Finance']).map((s) => s.key)).toEqual(['builtin'])
    expect(shownSections(sections, '', ['Support'])).toEqual([])
  })
})

describe('editing a template', () => {
  const detail = {
    ...item({ description: 'Checks the close.' }),
    section: 'mine',
    instructions: 'Do the close.',
    greeting: 'Which month?',
    tone: 'concise',
    category: 'Finance',
    suggested_schedule: { cadence: 'daily 07:00', text: 'Every day', prompt: 'Run it.' },
    source_agent_state: 'never_linked',
  } satisfies AgentTemplateDetail

  it('sends only what changed', () => {
    const before = draftOf(detail)
    expect(changedFields(before, { ...before })).toEqual({})
    expect(changedFields(before, { ...before, greeting: ' Hi ', suggested_schedule: '' })).toEqual({
      greeting: 'Hi',
      suggested_schedule: '',
    })
  })

  it('says why Update from agent is off', () => {
    expect(updateFromAgentReason(detail)).toBe('Saved before templates remembered their agent')
    expect(updateFromAgentReason({ ...detail, source_agent_state: 'gone' })).toBe(
      'The agent it came from was deleted',
    )
    expect(updateFromAgentReason({ ...detail, source_agent_state: 'linked' })).toBeNull()
  })
})

describe('readableInstructions', () => {
  it('drops heading marks, bold marks and a first line that repeats the name', () => {
    expect(
      readableInstructions(
        '# Renewal Prep\n\nPrepares a **renewal** brief.\n\n## When to use\nBefore a call.',
        'Renewal Prep',
      ),
    ).toBe('Prepares a renewal brief.\n\nWhen to use\nBefore a call.')
  })
})

describe('suggested templates in the New agent picker', () => {
  const many = (prefix: string, n: number) =>
    Array.from({ length: n }, (_, i) => item({ id: `${prefix}${i}`, name: `${prefix}${i}` }))

  it('puts yours and your team first, then a few built-ins, in the view order', () => {
    const sections: AgentTemplateSection[] = [
      { key: 'team', templates: many('t', 2) },
      { key: 'builtin', templates: many('b', 10) },
      { key: 'mine', templates: many('m', 1) },
    ]
    const picked = suggestedSections(sections)
    expect(picked.map((s) => s.key)).toEqual(['mine', 'team', 'builtin'])
    expect(picked.map((s) => s.templates.length)).toEqual([1, 2, 3])
  })

  it('caps your own at four when there are built-ins to show', () => {
    const picked = suggestedSections([
      { key: 'mine', templates: many('m', 7) },
      { key: 'builtin', templates: many('b', 5) },
    ])
    expect(picked.map((s) => s.templates.length)).toEqual([4, 2])
  })

  it('fills the space with your own when there are few built-ins', () => {
    const picked = suggestedSections([
      { key: 'mine', templates: many('m', 7) },
      { key: 'builtin', templates: many('b', 1) },
    ])
    expect(picked.map((s) => s.templates.length)).toEqual([5, 1])
  })
})

describe('template share marker', () => {
  it('flags a share still waiting and a declined one, and keeps the live reach in the row', () => {
    const waiting = item({ access: 'everyone', waiting_for: ['Finance'] })
    expect(templateShareMarker(waiting)).toEqual({
      tone: 'waiting',
      label: 'Waiting for approval: Finance',
    })
    expect(ownTemplateState(waiting)).toBe('Everyone')
    const inReview = item({ access: 'in_review', waiting_for: ['Finance'] })
    expect(ownTemplateState(inReview)).toBe('Private')
    expect(templateShareMarker(item({ declined_for: ['Sales'] }))).toEqual({
      tone: 'declined',
      label: 'Declined by an admin: Sales',
    })
    expect(templateShareMarker(item({}))).toBeNull()
  })
})
