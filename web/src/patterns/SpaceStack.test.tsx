import { render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { SpaceStack } from './SpaceStack'

const cover = (id: string) => ({ id, title: `Doc ${id}` })

describe('SpaceStack', () => {
  it('draws the first covers of a space and leaves the rest out', () => {
    const { container } = render(<SpaceStack covers={['a', 'b', 'c', 'd'].map(cover)} />)
    expect(container.textContent).toContain('Doc a')
    expect(container.textContent).not.toContain('Doc d')
  })

  it('draws no covers for a space with no artifacts', () => {
    const { container } = render(<SpaceStack covers={[]} />)
    expect(container.textContent).not.toContain('Doc')
  })
})
