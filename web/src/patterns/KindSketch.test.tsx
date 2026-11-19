import { render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { KindSketch, type SketchKind } from './KindSketch'

describe('KindSketch', () => {
  it.each<SketchKind>(['page', 'report', 'deck', 'sheet', 'app'])(
    'draws a %s with its title, hidden from assistive tech',
    (kind) => {
      const { container } = render(<KindSketch kind={kind} seed="a1" title="Q3 revenue review" />)
      const sketch = container.firstElementChild
      expect(sketch).toHaveAttribute('aria-hidden', 'true')
      expect(sketch).toHaveAttribute('data-kind', kind)
      expect(sketch).toHaveTextContent('Q3 revenue review')
    },
  )

  it('draws the same cover for the same artifact and a different one for its neighbour', () => {
    const html = (seed: string) =>
      render(<KindSketch kind="page" seed={seed} title="x" />).container.innerHTML
    expect(html('a')).toBe(html('a'))
    expect(html('a')).not.toBe(html('b'))
  })
})
