import { render, screen } from '@testing-library/react'
import type { ReactNode } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { relatedViewsSection } from './sections'

vi.mock('../../patterns/AppLink', () => ({
  AppLink: ({ href, children }: { href: string; children: ReactNode }) => (
    <a href={href}>{children}</a>
  ),
}))

describe('relatedViewsSection', () => {
  it("links to this person's Adoption page, Access and Tokens", () => {
    render(<>{relatedViewsSection('u 1', 'Agnes').body}</>)
    expect(screen.getByRole('link', { name: 'Adoption' }).getAttribute('href')).toBe(
      '/admin/adoption/users/u%201',
    )
    expect(screen.getByRole('link', { name: 'Access' }).getAttribute('href')).toBe('/admin/access')
    expect(screen.getByRole('link', { name: 'Tokens' }).getAttribute('href')).toBe('/admin/tokens')
  })
})
