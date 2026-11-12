import { describe, expect, it } from 'vitest'
import { markTableEdges } from './tableEdgeCue'

function box(scrollLeft: number, scrollWidth: number, clientWidth: number) {
  const el = document.createElement('div')
  Object.defineProperty(el, 'scrollLeft', { value: scrollLeft, configurable: true })
  Object.defineProperty(el, 'scrollWidth', { value: scrollWidth, configurable: true })
  Object.defineProperty(el, 'clientWidth', { value: clientWidth, configurable: true })
  return el
}

describe('markTableEdges', () => {
  it.each([
    ['fits', 0, 300, 300, false, false],
    ['more to the right', 0, 640, 320, false, true],
    ['scrolled to the middle', 100, 640, 320, true, true],
    ['scrolled to the end', 320, 640, 320, true, false],
  ])('%s', (_name, left, width, client, cueLeft, cueRight) => {
    const el = box(left, width, client)
    markTableEdges(el)
    expect(el.hasAttribute('data-cue-left')).toBe(cueLeft)
    expect(el.hasAttribute('data-cue-right')).toBe(cueRight)
  })
})
