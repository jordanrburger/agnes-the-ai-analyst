import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { GroupChips } from './GroupChips'
import type { PersonGroup } from './model'

const groups = (unlisted = -1): PersonGroup[] =>
  [1, 2, 3, 4, 5].map((n) => ({
    id: `g${n}`,
    label: `Group ${n}`,
    origin: 'google',
    unlisted: n === unlisted,
  }))

describe('the group chips', () => {
  it('shows up to max chips and links the rest to the profile', () => {
    render(<GroupChips groups={groups()} max={3} moreHref="/people/ann%40x.com" />)
    expect(screen.getByRole('link', { name: 'Group 1' }).getAttribute('href')).toBe(
      '/people/groups/g1',
    )
    expect(screen.getByRole('link', { name: 'Group 3' }).getAttribute('href')).toBe(
      '/people/groups/g3',
    )
    expect(screen.queryByRole('link', { name: 'Group 4' })).toBeNull()
    expect(screen.getByRole('link', { name: '+2 more' }).getAttribute('href')).toBe(
      '/people/ann%40x.com',
    )
  })

  it('marks an unlisted group and names the origin in the title', () => {
    render(<GroupChips groups={groups(2)} />)
    expect(screen.getAllByText('Unlisted')).toHaveLength(1)
    expect(screen.getByRole('link', { name: 'Group 1' }).getAttribute('title')).toBe(
      'Group 1 · Google Workspace',
    )
  })

  it('shows all of them without max', () => {
    render(<GroupChips groups={groups()} />)
    expect(screen.getAllByRole('link')).toHaveLength(5)
    expect(screen.queryByText(/more$/)).toBeNull()
  })
})
