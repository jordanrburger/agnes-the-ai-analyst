import { describe, expect, it } from 'vitest'
import { describePreview } from './approvalPreview'

describe('describePreview', () => {
  it('words a passage comment and keeps the quote context', () => {
    const out = describePreview(
      {
        kind: 'comment',
        readable: true,
        artifact_title: 'Q3 report',
        artifact_url: 'https://x.test/a/1',
        version: 2,
        quote: 'grew 4%',
        quote_prefix: 'sales ',
        body: 'Check this',
      },
      'Agnes',
    )
    expect(out).toMatchObject({
      question: 'Comment on a passage on Q3 report (version 2)?',
      allowLabel: 'Post comment',
      denyLabel: "Don't post",
      danger: false,
      card: { quote: 'grew 4%', body: 'Check this', quoteContext: 'Found after “sales ”.' },
      link: { href: 'https://x.test/a/1', label: 'Open the artifact' },
    })
  })

  it('says what a version does to live data and the design system', () => {
    const out = describePreview(
      {
        kind: 'version',
        new_version: 3,
        version: 2,
        head_pinned: true,
        readable: false,
        design_system: { new: 'Brand', current: 'Old', changed: true },
        live_data: { comparable: true, submitted: 1, current: 0, added: ['sales'], queries: [] },
      },
      'Agnes',
    )
    expect(out?.question).toBe(
      'Publish version 3 of an artifact you cannot open (readers keep seeing pinned version 2)?',
    )
    expect(out?.notes).toEqual([
      'Design system: Brand (the current version uses Old).',
      'Adds live data: 1 query (sales); the current version has none.',
    ])
    expect(out?.link).toBeUndefined()
  })

  it('refuses an action that will fail and marks a destructive one as danger', () => {
    const out = describePreview(
      {
        kind: 'action',
        tool: 'mcp__agnes__artifact_trash',
        headline: 'Move to trash',
        sentence: [{ text: 'move ' }, { text: 'Q3', em: true }, { text: ' to the trash.' }],
        refusals: ['it is shared'],
        facts: [{ label: 'Artifact', value: 'Q3' }],
        link: 'javascript:alert(1)',
      },
      'Agnes',
    )
    expect(out).toMatchObject({
      question: 'Move Q3 to the trash?',
      allowLabel: 'Move to trash',
      danger: true,
      refusal:
        'This request will fail even if you allow it: it is shared. Deny it and ask Agnes again.',
      facts: [{ label: 'Artifact', value: 'Q3' }],
    })
    expect(describePreview({ kind: 'bogus' }, 'Agnes')).toBeNull()
  })

  it('names the password buttons after what the call does', () => {
    const preview = {
      kind: 'action',
      tool: 'mcp__agnes__artifact_password',
      headline: 'Link password',
      sentence: [{ text: 'change the link password.' }],
    }
    expect(describePreview(preview, 'Agnes', { clear: true })).toMatchObject({
      allowLabel: 'Remove password',
      denyLabel: 'Keep password',
    })
    expect(describePreview(preview, 'Agnes', { password: 'x' })).toMatchObject({
      allowLabel: 'Set password',
      denyLabel: "Don't set",
    })
  })

  it('words a workflow version save with its change list, stale refusal and notes', () => {
    const out = describePreview(
      {
        kind: 'action',
        tool: 'mcp__agnes__workflow_update',
        headline: 'Save a new version of Weekly report, based on version 2',
        sentence: [
          { text: 'save a new version', strong: true },
          { text: ' of ' },
          { text: 'Weekly report', em: true },
          { text: ', based on version 2' },
          { text: '.' },
        ],
        notes: ['Saves a new version. Does not activate or run it.'],
        refusals: ['Version 2 is no longer the latest (latest is 3); this save will be refused'],
        warnings: ['Could not compare with version 2; showing the proposed definition.'],
        facts: [
          { label: "Agent's explanation", value: 'Adds a Linear comment.' },
          { label: 'Step added', value: 'notify: writes: Linear: comment on an issue' },
        ],
      },
      'Agnes',
    )
    expect(out).toMatchObject({
      question: 'Save a new version of Weekly report, based on version 2?',
      allowLabel: 'Save version',
      denyLabel: "Don't save",
      danger: false,
      notes: ['Saves a new version. Does not activate or run it.'],
      warnings: ['Could not compare with version 2; showing the proposed definition.'],
      facts: [
        { label: "Agent's explanation", value: 'Adds a Linear comment.' },
        { label: 'Step added', value: 'notify: writes: Linear: comment on an issue' },
      ],
    })
    expect(out?.refusal).toContain('Version 2 is no longer the latest (latest is 3)')
  })
})
