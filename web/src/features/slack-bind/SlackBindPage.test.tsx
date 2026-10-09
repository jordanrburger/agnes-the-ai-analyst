import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { SlackBindPage } from './SlackBindPage'

describe('SlackBindPage', () => {
  it('redeems the code on confirm', async () => {
    const bind = vi.fn().mockResolvedValue('ok')
    render(<SlackBindPage brand="Agnes" email="a@example.com" code="123456" bind={bind} />)
    fireEvent.click(screen.getByRole('button'))
    await waitFor(() => expect(bind).toHaveBeenCalledWith('123456'))
  })

  it('never calls the API without a code', () => {
    const bind = vi.fn()
    render(<SlackBindPage brand="Agnes" email="a@example.com" code={null} bind={bind} />)
    expect(bind).not.toHaveBeenCalled()
  })
})
