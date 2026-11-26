import { describe, expect, it } from 'vitest'
import { problemText } from './agentAccessProblems'

describe('problemText', () => {
  it('names the action and the missing path for action_path_invalid', () => {
    const text = problemText({ code: 'action_path_invalid', detail: 'action=add_note' })
    expect(text).toContain('action "add_note"')
    expect(text).toContain('"path"')
    expect(text).not.toContain('has a problem')
  })

  it('says why a manifest is missing from the deployed version', () => {
    expect(
      problemText({ code: 'manifest_missing', detail: 'agnes-config/views.json is missing' }),
    ).toContain('deployed version')
  })

  it('explains identity_headers_missing', () => {
    expect(problemText({ code: 'identity_headers_missing', detail: '' })).toContain(
      'identity_headers',
    )
  })

  it('keeps a server sentence that already reads as one', () => {
    expect(
      problemText({
        code: 'about_whatever',
        detail: 'Add an `about` text saying what the app is for.',
      }),
    ).toBe('Add an `about` text saying what the app is for.')
  })

  it('shows the code and detail for a code it does not know', () => {
    const text = problemText({ code: 'brand_new_rule', detail: 'view=x' })
    expect(text).toContain('Brand new rule')
    expect(text).toContain('view=x')
  })

  it('names the tab for an unknown tab on any kind', () => {
    expect(
      problemText({ code: 'view_tab_unknown', detail: 'view=open-items, tab=nope' }),
    ).toContain('tab "nope"')
  })
})
