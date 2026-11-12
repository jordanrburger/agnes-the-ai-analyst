import { render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { GlassIcon } from './GlassIcon'
import { KindTile } from './KindTile'

describe('GlassIcon', () => {
  it('draws the colour tile behind the glass only when glass is on', () => {
    const { container, rerender } = render(
      <GlassIcon size={36} radius={12} colour="red" soft="pink" ink="red">
        <svg />
      </GlassIcon>,
    )
    expect(container.querySelector('.glass-icon[data-glass] .glass-icon__back')).not.toBeNull()
    rerender(
      <GlassIcon size={36} radius={12} colour="red" soft="pink" ink="red" glass={false}>
        <svg />
      </GlassIcon>,
    )
    expect(container.querySelector('.glass-icon__back')).toBeNull()
    expect(container.querySelector('.glass-icon')?.hasAttribute('data-glass')).toBe(false)
  })

  it('keeps every kind tile a plain soft tile', () => {
    const { container } = render(
      <>
        <KindTile kind="data" size={44} />
        <KindTile kind="data" size={32} />
        <KindTile kind="group" size={44} />
      </>,
    )
    const tiles = container.querySelectorAll('[data-kind-tile]')
    expect(tiles).toHaveLength(3)
    expect([...tiles].map((t) => t.hasAttribute('data-glass'))).toEqual([false, false, false])
  })
})
