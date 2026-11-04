import { render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { SpaceStack } from './SpaceStack'

const cover = (id: string) => ({ id, title: `Doc ${id}` })

describe('SpaceStack', () => {
  it('stacks at most three covers, the first one in front', () => {
    const { container } = render(<SpaceStack covers={['a', 'b', 'c', 'd'].map(cover)} />)
    const cards = container.querySelectorAll('.space-stack__sheet')
    expect(cards).toHaveLength(3)
    expect(cards[cards.length - 1]?.getAttribute('data-depth')).toBe('0')
  })

  it('shows the layers mark for a space with no documents', () => {
    const { container } = render(<SpaceStack covers={[]} />)
    expect(container.querySelector('.space-stack__empty')).not.toBeNull()
    expect(container.querySelector('.space-stack__sheet')).toBeNull()
  })
})
