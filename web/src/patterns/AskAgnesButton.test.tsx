import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { AskAgnesButton } from './AskAgnesButton'
import { ASK_EVENT, type AskEventDetail } from './askHandoff'

afterEach(() => vi.restoreAllMocks())

describe('AskAgnesButton', () => {
  it('hands the prompt to Ask anywhere without sending it', async () => {
    const seen: string[] = []
    const take = (event: Event) => {
      seen.push((event as CustomEvent<AskEventDetail>).detail.text)
      event.preventDefault()
    }
    window.addEventListener(ASK_EVENT, take)
    render(<AskAgnesButton prompt="Make me a weekly revenue report" />)
    await userEvent.click(screen.getByRole('button', { name: 'Ask Agnes to make one' }))
    window.removeEventListener(ASK_EVENT, take)
    expect(seen).toEqual(['Make me a weekly revenue report'])
  })
})
