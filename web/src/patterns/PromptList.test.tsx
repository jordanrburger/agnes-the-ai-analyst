import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { chatHref, PromptList } from './PromptList'

describe('PromptList', () => {
  it('links each prompt to a chat pre-filled with it when the reader can chat', () => {
    render(<PromptList prompts={['What were total sales last week?']} canChat />)
    const link = screen.getByRole('link', { name: 'What were total sales last week?' })
    expect(link).toHaveAttribute('href', chatHref('What were total sales last week?'))
    expect(screen.queryByText(/Chat isn't turned on/)).not.toBeInTheDocument()
  })

  it('explains where to ask and offers a copy button per prompt without chat', () => {
    render(<PromptList prompts={['What were total sales last week?']} canChat={false} />)
    expect(screen.getByText(/Chat isn't turned on for your account/)).toBeInTheDocument()
    const item = screen.getByText('What were total sales last week?').closest('li') as HTMLElement
    expect(within(item).getByRole('button')).toBeInTheDocument()
  })

  it('encodes the prompt into the chat link', () => {
    expect(chatHref('a & b?')).toBe('/chat?q=a%20%26%20b%3F')
  })
})
