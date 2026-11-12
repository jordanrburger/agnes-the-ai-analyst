import { TooltipProvider } from '@keboola/design'
import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { AuthorTrust, TagChip, TrustBadge } from './ResourceMarks'

describe('ResourceMarks', () => {
  it('renders a tag chip', () => {
    render(<TagChip active>q4</TagChip>)
    expect(screen.getByText('q4')).toBeInTheDocument()
  })

  it('explains each trust level in its title', () => {
    render(
      <>
        <TrustBadge level="verified" />
        <TrustBadge level="community" />
      </>,
    )
    expect(screen.getByText('Verified')).toHaveAttribute(
      'title',
      expect.stringContaining('checked'),
    )
    expect(screen.getByText('Community')).toHaveAttribute(
      'title',
      expect.stringContaining('not checked'),
    )
  })

  it('names an author’s trust as words beside the author, never as a tag chip', () => {
    render(
      <TooltipProvider>
        <AuthorTrust level="verified" />
        <AuthorTrust level="community" />
      </TooltipProvider>,
    )
    expect(screen.getByLabelText(/Verified: written by a user/)).toHaveTextContent('Verified')
    expect(screen.getByLabelText(/Community: written by a user/)).toHaveTextContent('Community')
  })
})
