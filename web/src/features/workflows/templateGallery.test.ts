import { describe, expect, it } from 'vitest'
import { newDraft, titleFrom, workflowName } from './templateGallery'

describe('titleFrom', () => {
  it('takes the name the person gives, quoted or written as a slug', () => {
    expect(titleFrom('Build a parts-support workflow. Name it "Parts support" please.')).toBe(
      'Parts support',
    )
    expect(
      titleFrom('Parts support for customers, named uc-1-parts-support, with an approval'),
    ).toBe('uc-1-parts-support')
  })

  it('otherwise gives a short summary, not the whole prompt', () => {
    expect(
      titleFrom(
        'Weekly CFO brief: every Monday morning, and whenever the CFO asks, read the finance data and write a one page brief',
      ),
    ).toBe('Weekly CFO brief')
    const long = titleFrom(
      'Read every ticket that arrives and sort them by the car and part asked for without delay',
    )
    expect(Array.from(long).length).toBeLessThanOrEqual(61)
    expect(long.endsWith('…')).toBe(true)
  })

  it('does not take the word after name for a name', () => {
    expect(titleFrom('Name the people who are away. Then post them.')).toBe(
      'Name the people who are away',
    )
  })
})

describe('newDraft', () => {
  it('names the workflow in the YAML after the title it chose', () => {
    const draft = newDraft(null, 'Parts support. Name it "uc-1-parts-support".')
    expect(draft?.title).toBe('uc-1-parts-support')
    expect(draft?.yaml).toContain('workflow: "uc-1-parts-support"')
    expect(workflowName('uc-1-parts-support')).toBe('uc-1-parts-support')
  })
})
