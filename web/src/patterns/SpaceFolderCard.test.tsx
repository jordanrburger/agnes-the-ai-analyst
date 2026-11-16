import { render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { SpaceFolderCard } from './SpaceFolderCard'

describe('SpaceFolderCard', () => {
  it('names the first three artifacts on their sheets and leaves the rest out', () => {
    const { container } = render(
      <SpaceFolderCard seed="s" titles={['Travel rules', 'Expense policy', 'Budget', 'Extra']}>
        <span>Team policies</span>
      </SpaceFolderCard>,
    )
    expect(container.querySelectorAll('.space-folder-card__sheet')).toHaveLength(3)
    expect(container.textContent).toContain('Travel rules')
    expect(container.textContent).toContain('Budget')
    expect(container.textContent).not.toContain('Extra')
  })

  it('puts the cover on the first sheet and shows badges over the pocket', () => {
    const { container } = render(
      <SpaceFolderCard
        seed="s"
        titles={['Travel rules']}
        cover="/cover.png"
        badges={<span className="card-badges">2 comments</span>}
      >
        <span>Board packs</span>
      </SpaceFolderCard>,
    )
    expect(container.querySelector('.space-folder-card__sheet[data-slot="0"] img')).not.toBeNull()
    expect(container.querySelector('.space-folder-card__badges')?.textContent).toBe('2 comments')
  })

  it('shows an empty sheet outline for a space with no artifacts', () => {
    const { container } = render(
      <SpaceFolderCard seed="s" titles={[]}>
        <span>Hiring</span>
      </SpaceFolderCard>,
    )
    expect(container.querySelector('.space-folder-card__ghost')).not.toBeNull()
  })
})
