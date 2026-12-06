import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

const css = (path: string): string => readFileSync(new URL(path, import.meta.url), 'utf8')

describe('the zoom controls and the docked save bar', () => {
  it('give the zoom buttons an opaque background and clear the voice button', () => {
    const flow = css('../../patterns/FlowDiagram.css')
    expect(flow).toMatch(/\.flow-diagram__zoom button\s*{[^}]*background: var\(--ds-surface\)/)
    expect(flow).toMatch(/\.flow-diagram__zoom\s*{[^}]*var\(--voice-mode-room, 0px\)/)
  })

  it('sticks the docked panel footer to the bottom', () => {
    const patterns = css('../../patterns/patterns.css')
    expect(patterns).toMatch(/\.side-panel--docked__footer\s*{\s*position: sticky;\s*bottom: 0;/)
  })
})

describe('the zoom strip and an open step card', () => {
  const flow = css('../../patterns/FlowDiagram.css')

  it('takes pointer events only on its buttons and minimap', () => {
    expect(flow).toMatch(/\.flow-diagram__zoom \{[^}]*pointer-events: none/s)
    expect(flow).toMatch(
      /\.flow-diagram__zoom > \*,\s*\.flow-diagram__zoom \.flow-diagram__minimap \{\s*pointer-events: auto/,
    )
  })

  it('lies under the diagram while a card is open', () => {
    expect(flow).toMatch(/:has\(\.flow-diagram__card\) \.react-flow \{\s*z-index: 7/)
  })

  it('does not cut the group hint to a few letters', () => {
    expect(flow).toMatch(/\.flow-diagram__group-detail\[data-cut\] \{\s*visibility: hidden/)
  })
})
