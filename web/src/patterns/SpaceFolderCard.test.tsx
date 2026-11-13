import { render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { SpaceFolderCard } from './SpaceFolderCard'

describe('SpaceFolderCard', () => {
  it('titles only the front sheet and draws at most three', () => {
    const { container } = render(
      <SpaceFolderCard seed="s" titles={['Travel rules', 'Expense policy', 'Budget', 'Extra']}>
        <span>Team policies</span>
      </SpaceFolderCard>,
    )
    expect(container.querySelectorAll('.space-folder-card__sheet')).toHaveLength(3)
    expect(container.textContent).toContain('Travel rules')
    expect(container.textContent).not.toContain('Expense policy')
    expect(container.textContent).toContain('Team policies')
  })

  it('puts the cover on the front sheet', () => {
    const { container } = render(
      <SpaceFolderCard seed="s" titles={['Travel rules']} cover="/cover.png">
        <span>Board packs</span>
      </SpaceFolderCard>,
    )
    expect(container.querySelector('.space-folder-card__sheet[data-slot="0"] img')).not.toBeNull()
    expect(container.textContent).not.toContain('Travel rules')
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
