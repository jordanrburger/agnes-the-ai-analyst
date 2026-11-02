import { describe, expect, it } from 'vitest'
import { bundleChanged, bundleFromHtml, loadedBundle } from './bundle'

const page = (...files: string[]) =>
  `<html><head>${files
    .map((file) => `<script type="module" src="${file}"></script>`)
    .join('')}<script src="/other.js"></script></head><body></body></html>`

describe('the bundle the page runs', () => {
  it('is the set of built script files, however the page was written', () => {
    const doc = new DOMParser().parseFromString(
      page('/static/spa/assets/b-2.js', '/static/spa/assets/a-1.js'),
      'text/html',
    )
    expect(loadedBundle(doc)).toBe(
      bundleFromHtml(page('/static/spa/assets/a-1.js', '/static/spa/assets/b-2.js')),
    )
  })

  it('is empty when no built bundle is on the page, as with a dev server', () => {
    expect(bundleFromHtml(page())).toBe('')
  })

  it('shows a change only when both are known and differ', () => {
    const before = bundleFromHtml(page('/static/spa/assets/index-aaa.js'))
    const after = bundleFromHtml(page('/static/spa/assets/index-bbb.js'))
    expect(bundleChanged(before, before)).toBe(false)
    expect(bundleChanged(before, after)).toBe(true)
    expect(bundleChanged('', after)).toBe(false)
    expect(bundleChanged(before, '')).toBe(false)
  })
})
