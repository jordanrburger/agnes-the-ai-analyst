import { render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { KindSketch, type SketchKind } from './KindSketch'

describe('KindSketch', () => {
  it.each<[SketchKind, string]>([
    ['page', '.kind-sketch__window'],
    ['report', '.kind-sketch__bars'],
    ['deck', '.kind-sketch__slide'],
    ['sheet', '.kind-sketch__cells'],
    ['app', '.kind-sketch__band'],
  ])('draws a %s with its title and its own layout, hidden from assistive tech', (kind, part) => {
    const { container } = render(<KindSketch kind={kind} seed="a1" title="Q3 revenue review" />)
    const sketch = container.querySelector('.kind-sketch')
    expect(sketch).toHaveAttribute('aria-hidden', 'true')
    expect(sketch).toHaveAttribute('data-kind', kind)
    expect(sketch).toHaveTextContent('Q3 revenue review')
    expect(container.querySelector(part)).not.toBeNull()
  })

  it('places the colour field from the seed, so neighbours differ and a reload does not', () => {
    const style = (seed: string) =>
      render(<KindSketch kind="page" seed={seed} title="x" />)
        .container.querySelector<HTMLElement>('.kind-sketch')
        ?.getAttribute('style')
    expect(style('a')).toBe(style('a'))
    expect(style('a')).not.toBe(style('b'))
  })
})
