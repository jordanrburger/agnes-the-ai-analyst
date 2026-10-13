import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { ExpandableImage } from './ExpandableImage'

describe('ExpandableImage', () => {
  it('opens from the keyboard into a titled dialog and gives focus back on Escape', async () => {
    const user = userEvent.setup()
    render(<ExpandableImage src="/shot.png" alt="shot.png" />)
    const trigger = screen.getByRole('button', { name: 'View shot.png at full size' })
    await user.tab()
    expect(trigger).toHaveFocus()
    await user.keyboard('{Enter}')
    const dialog = screen.getByRole('dialog', { name: 'shot.png' })
    expect(dialog.querySelector('img')).toHaveAttribute('src', '/shot.png')
    expect(dialog).toContainElement(document.activeElement as HTMLElement)
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(trigger).toHaveFocus()
    await user.keyboard(' ')
    expect(screen.getByRole('dialog', { name: 'shot.png' })).toBeInTheDocument()
  })

  it('closes from its close button', async () => {
    const user = userEvent.setup()
    render(<ExpandableImage src="/shot.png" alt="shot.png" />)
    await user.click(screen.getByRole('button', { name: 'View shot.png at full size' }))
    await user.click(screen.getByRole('button', { name: 'Close' }))
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('names an image that has no alt text', () => {
    render(<ExpandableImage src="/shot.png" alt="" />)
    expect(screen.getByRole('button', { name: 'View image at full size' })).toBeInTheDocument()
  })
})
