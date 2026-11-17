import { render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { SpaceFolderCard } from './SpaceFolderCard'

describe('SpaceFolderCard', () => {
  it('names the first three artifacts on their sheets and leaves the rest out', () => {
    const { container } = render(
      <SpaceFolderCard seed="s" titles={['Travel rules', 'Expense policy', 'Budget', 'Extra']} />,
    )
    expect(container.querySelectorAll('.space-folder-card__sheet')).toHaveLength(3)
    expect(container.textContent).toContain('Travel rules')
    expect(container.textContent).toContain('Budget')
    expect(container.textContent).not.toContain('Extra')
  })

  it('puts the cover on the first sheet, badges above the front and the count on it', () => {
    const { container } = render(
      <SpaceFolderCard
        seed="s"
        titles={['Travel rules']}
        cover="/cover.png"
        badges={<span className="card-badges">2 comments</span>}
        label={<span>1 artifact</span>}
      />,
    )
    expect(container.querySelector('.space-folder-card__sheet[data-slot="0"] img')).not.toBeNull()
    expect(container.querySelector('.space-folder-card__front .card-badges')?.textContent).toBe(
      '2 comments',
    )
    expect(container.querySelector('.space-folder-card__label')?.textContent).toBe('1 artifact')
  })

  it('shows an empty sheet outline for a space with no artifacts', () => {
    const { container } = render(<SpaceFolderCard seed="s" titles={[]} />)
    expect(container.querySelector('.space-folder-card__ghost')).not.toBeNull()
  })
})
