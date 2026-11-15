import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { CommentFocus } from './AssistantPanel'

function link(open = true) {
  return {
    get: vi.fn(() => ({
      author: 'Dana',
      quote: 'Book economy for flights under 6 hours.',
      body: 'Is 6 hours door to door or flight time only?',
      open,
    })),
    show: vi.fn(),
    resolve: vi.fn(),
  }
}

describe('CommentFocus', () => {
  it('keeps the comment being fixed in view with a way back to it', async () => {
    const user = userEvent.setup()
    const l = link()
    render(<CommentFocus link={l} id="c1" applied={false} />)
    expect(screen.getByText('Fixing Dana’s comment')).toBeInTheDocument()
    expect(screen.getByText('Book economy for flights under 6 hours.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Resolve on publish' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Back to comment' }))
    expect(l.show).toHaveBeenCalledWith('c1')
  })

  it('offers Resolve once the fix is applied and the comment is still open', async () => {
    const user = userEvent.setup()
    const l = link()
    render(<CommentFocus link={l} id="c1" applied />)
    await user.click(screen.getByRole('button', { name: 'Resolve on publish' }))
    expect(l.resolve).toHaveBeenCalledWith('c1')
  })

  it('offers no Resolve on a comment that is already resolved', () => {
    render(<CommentFocus link={link(false)} id="c1" applied />)
    expect(screen.queryByRole('button', { name: 'Resolve on publish' })).not.toBeInTheDocument()
  })
})
