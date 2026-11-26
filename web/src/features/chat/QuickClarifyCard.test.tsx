import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { QuickClarifyCard } from './QuickClarifyCard'

const steps = [
  {
    question: 'How should internal people be identified?',
    header: 'Internal split',
    multiSelect: false,
    options: [
      { id: 'domain', label: 'By email domain', description: 'Company domain is internal' },
      { id: 'instance', label: 'By instance name', description: 'Needs a list from you' },
    ],
  },
] as const

describe('QuickClarifyCard', () => {
  it('moves the pick to the Something else row once you type your own answer', async () => {
    const onSubmit = vi.fn()
    render(
      <QuickClarifyCard title="Agnes asks" steps={steps} sending={false} onSubmit={onSubmit} />,
    )
    const domain = screen.getByRole('radio', { name: /By email domain/ })
    await userEvent.click(domain)
    expect(domain).toBeChecked()
    await userEvent.type(screen.getByRole('textbox', { name: 'Something else' }), 'Both')
    expect(domain).not.toBeChecked()
    expect(screen.getByRole('radio', { name: 'Something else' })).toBeChecked()
    await userEvent.click(screen.getByRole('button', { name: /Send/ }))
    expect(onSubmit).toHaveBeenCalledWith({ selections: { 1: [] }, customAnswers: { 1: 'Both' } })
  })

  it('drops the earlier pick when you choose Something else, so Enter waits for your answer', async () => {
    const onSubmit = vi.fn()
    render(
      <QuickClarifyCard title="Agnes asks" steps={steps} sending={false} onSubmit={onSubmit} />,
    )
    const domain = screen.getByRole('radio', { name: /By email domain/ })
    await userEvent.click(domain)
    await userEvent.click(screen.getByRole('radio', { name: 'Something else' }))
    expect(domain).not.toBeChecked()
    expect(screen.getByRole('radio', { name: 'Something else' })).toBeChecked()
    await userEvent.keyboard('{Enter}')
    expect(onSubmit).not.toHaveBeenCalled()
  })

  it('shows nothing picked after you type an answer and delete it again', async () => {
    render(<QuickClarifyCard title="Agnes asks" steps={steps} sending={false} onSubmit={vi.fn()} />)
    await userEvent.click(screen.getByRole('radio', { name: /By email domain/ }))
    const field = screen.getByRole('textbox', { name: 'Something else' })
    await userEvent.type(field, 'Both')
    expect(screen.getByRole('radio', { name: 'Something else' })).toBeChecked()
    await userEvent.clear(field)
    expect(screen.queryByRole('radio', { checked: true })).toBeNull()
    expect(screen.getByRole('button', { name: /Send/ })).toHaveAttribute('aria-disabled', 'true')
  })
})
