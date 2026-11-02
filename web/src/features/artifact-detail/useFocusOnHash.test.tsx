import { describe, expect, it } from 'vitest'
import { focusHashTarget } from './useFocusOnHash'

function section(id: string, html: string) {
  const root = document.createElement('section')
  root.id = id
  root.innerHTML = html
  document.body.replaceChildren(root)
  return root
}

describe('focusHashTarget', () => {
  it('puts the cursor in the expiry date for #lifecycle', () => {
    section('lifecycle', '<select></select><input type="date" aria-label="Valid until">')
    expect(focusHashTarget('#lifecycle')).toBe(true)
    expect(document.activeElement).toHaveAttribute('aria-label', 'Valid until')
  })

  it('falls back to the first lifecycle field while a draft has no expiry date', () => {
    section('lifecycle', '<input type="text" aria-label="Status">')
    expect(focusHashTarget('#lifecycle')).toBe(true)
    expect(document.activeElement).toHaveAttribute('aria-label', 'Status')
  })

  it('moves focus to Add tag for #pd-tags', () => {
    section(
      'pd-tags',
      '<button type="button">Remove</button><button type="button">Add tag</button>',
    )
    expect(focusHashTarget('#pd-tags')).toBe(true)
    expect(document.activeElement).toHaveTextContent('Add tag')
  })

  it('leaves focus alone for any other hash', () => {
    section('pd-access', '<button type="button">Share</button>')
    expect(focusHashTarget('#pd-access')).toBe(false)
  })
})
