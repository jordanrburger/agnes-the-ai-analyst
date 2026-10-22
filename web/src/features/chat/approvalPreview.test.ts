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
})
