import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { SlackBindPage } from './SlackBindPage'

describe('SlackBindPage', () => {
  it('redeems the code on confirm and shows the result', async () => {
    const bind = vi.fn().mockResolvedValue('ok')
    render(<SlackBindPage brand="Agnes" email="a@example.com" code="123456" bind={bind} />)
    fireEvent.click(screen.getByRole('button'))
    expect(await screen.findByRole('heading', { name: /Slack connected/ })).toBeInTheDocument()
    expect(bind).toHaveBeenCalledWith('123456')
  })

  it('refuses without a code and never calls the API', () => {
    const bind = vi.fn()
    render(<SlackBindPage brand="Agnes" email="a@example.com" code={null} bind={bind} />)
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
    expect(bind).not.toHaveBeenCalled()
  })
})
