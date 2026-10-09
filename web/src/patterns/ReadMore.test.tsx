import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ReadMore } from './ReadMore'

function fakeHeights(scroll: number, client: number) {
  vi.spyOn(HTMLElement.prototype, 'scrollHeight', 'get').mockReturnValue(scroll)
  vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(client)
}

afterEach(() => vi.restoreAllMocks())

describe('ReadMore', () => {
  it('clamps long text and expands it on "Read more"', () => {
    fakeHeights(200, 48)
    render(
      <ReadMore lines={2}>
        <p>Long text</p>
      </ReadMore>,
    )
    const toggle = screen.getByRole('button')
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(toggle)
    expect(screen.getByRole('button')).toHaveAttribute('aria-expanded', 'true')
  })

  it('shows short text as is, without a toggle', () => {
    fakeHeights(40, 48)
    render(
      <ReadMore>
        <p>Short text</p>
      </ReadMore>,
    )
    expect(screen.getByText('Short text')).toBeInTheDocument()
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
  })

  it('opens when keyboard focus moves into the clipped text', () => {
    fakeHeights(200, 48)
    render(
      <ReadMore lines={2}>
        <a href="#later">A link below the cut</a>
      </ReadMore>,
    )
    fireEvent.focus(screen.getByRole('link'))
    expect(screen.getByRole('button')).toHaveAttribute('aria-expanded', 'true')
  })
})
