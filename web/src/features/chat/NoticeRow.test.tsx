import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { NoticeRow } from './NoticeRow'
import type { ChatNotice } from './model'

const engine: ChatNotice = {
  id: 'n1',
  tone: 'warn',
  text: "Chat isn't set up on this instance yet, so Agnes can't answer. Your question is saved.",
  retry: false,
  cause: 'engine',
}

describe('NoticeRow for a missing chat engine', () => {
  it('offers members nothing to click, not even Ask again', () => {
    render(<NoticeRow inline notice={engine} onContinue={null} onRetry={() => undefined} />)
    expect(screen.queryByRole('button', { name: 'Ask again' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Set up chat' })).toBeNull()
  })

  it('takes admins to the chat engine setup', () => {
    const setup = vi.fn()
    render(
      <NoticeRow
        inline
        notice={engine}
        onContinue={null}
        onRetry={() => undefined}
        onSetupEngine={setup}
      />,
    )
    fireEvent.click(screen.getByRole('button', { name: 'Set up chat' }))
    expect(setup).toHaveBeenCalledOnce()
  })
})
