import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { IndexCardLink } from './IndexCardLink'

describe('IndexCardLink', () => {
  it('renders one link to the record holding its title, description and detail', () => {
    render(
      <IndexCardLink
        href="/documentation/agents"
        title="Agents"
        description="Named, scoped agents."
        detail="…an agent works on your own access…"
      />,
    )
    const link = screen.getByRole('link', { name: /Agents Named, scoped agents\. …an agent/ })
    expect(link).toHaveAttribute('href', '/documentation/agents')
    expect(screen.getAllByRole('link')).toHaveLength(1)
  })

  it('draws the link as card text, not as a link', () => {
    render(<IndexCardLink href="/x" title="X" />)
    expect(screen.getByRole('link')).toHaveClass('tw:text-foreground', 'tw:no-underline')
  })

  it('omits the description and detail when they are not given', () => {
    render(<IndexCardLink href="/x" title="Only a title" />)
    expect(screen.getByRole('link').children).toHaveLength(1)
  })
})
