import { render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { SpaceStack } from './SpaceStack'

const cover = (id: string) => ({ id, title: `Doc ${id}` })

describe('SpaceStack', () => {
  it('draws up to three unnamed sheets for the first covers of a space', () => {
    const { container } = render(<SpaceStack covers={['a', 'b', 'c', 'd'].map(cover)} />)
    expect(container.querySelectorAll('.space-folder__paper')).toHaveLength(3)
    expect(container.textContent).not.toContain('Doc')
  })

  it('draws no covers for a space with no artifacts', () => {
    const { container } = render(<SpaceStack covers={[]} />)
    expect(container.textContent).not.toContain('Doc')
  })
})
