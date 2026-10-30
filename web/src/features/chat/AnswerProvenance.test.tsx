import { TooltipProvider } from '@keboola/design'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { AnswerProvenance } from './AnswerProvenance'
import type { ChatMessage } from './model'

const message: ChatMessage = {
  id: 'm1',
  role: 'assistant',
  parts: [{ type: 'text', text: 'Net revenue grew 9% on Q2.' }],
  sources: {
    declared: true,
    claims: [
      { kind: 'table', ref: 'orders', verified: true },
      { kind: 'table', ref: 'fx_rates_daily', verified: false },
      { kind: 'assumption', ref: 'EUR at the order date', origin: 'judgment' },
    ],
  },
}

const renderProvenance = (onOpen = vi.fn()) => {
  render(
    <TooltipProvider>
      <AnswerProvenance message={message} citations={{ onOpen }} />
    </TooltipProvider>,
  )
  return onOpen
}

const sourcesButton = () => screen.getByRole('button', { name: /2 sources/ })

describe('AnswerProvenance in the new look', () => {
  beforeEach(() => {
    document.documentElement.dataset.look = 'next'
  })
  afterEach(() => {
    delete document.documentElement.dataset.look
  })

  it('sums sources, unchecked ones and assumptions in one line', () => {
    renderProvenance()
    const button = sourcesButton()
    expect(button).toHaveTextContent('2 sources')
    expect(button).toHaveTextContent('1 not checked')
    expect(button).toHaveTextContent('1 assumption')
    expect(button).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByText('Used to answer')).not.toBeInTheDocument()
  })

  it('lists sources by whether they were used, with the assumptions', async () => {
    const user = userEvent.setup()
    renderProvenance()
    await user.click(sourcesButton())
    const list = await screen.findByRole('dialog', { name: 'Sources' })
    expect(list).toHaveTextContent('Used to answer')
    expect(list).toHaveTextContent('orders')
    expect(list).toHaveTextContent('Named in the answer, not checked')
    expect(list).toHaveTextContent('fx_rates_daily')
    expect(list).toHaveTextContent('Assumptions')
    expect(list).toHaveTextContent('EUR at the order date')
  })

  it('opens a source in the side panel and closes the list', async () => {
    const user = userEvent.setup()
    const onOpen = renderProvenance()
    await user.click(sourcesButton())
    await user.click(await screen.findByText('fx_rates_daily'))
    expect(onOpen).toHaveBeenCalledWith(
      { kind: 'table', ref: 'fx_rates_daily', verified: false },
      'm1:1',
    )
    await waitFor(() =>
      expect(screen.queryByRole('dialog', { name: 'Sources' })).not.toBeInTheDocument(),
    )
  })

  it('closes on a second click of the line', async () => {
    const user = userEvent.setup()
    renderProvenance()
    await user.click(sourcesButton())
    await screen.findByRole('dialog', { name: 'Sources' })
    await user.click(sourcesButton())
    await waitFor(() =>
      expect(screen.queryByRole('dialog', { name: 'Sources' })).not.toBeInTheDocument(),
    )
    expect(sourcesButton()).toHaveAttribute('aria-expanded', 'false')
  })

  it('moves keyboard focus into the list when it is opened', async () => {
    const user = userEvent.setup()
    renderProvenance()
    sourcesButton().focus()
    await user.keyboard('{Enter}')
    const list = await screen.findByRole('dialog', { name: 'Sources' })
    await waitFor(() => expect(list.contains(document.activeElement)).toBe(true))
    expect(document.activeElement).toHaveTextContent('orders')
  })

  it('closes on Escape and returns focus to the line', async () => {
    const user = userEvent.setup()
    renderProvenance()
    await user.click(sourcesButton())
    await screen.findByRole('dialog', { name: 'Sources' })
    await user.keyboard('{Escape}')
    await waitFor(() =>
      expect(screen.queryByRole('dialog', { name: 'Sources' })).not.toBeInTheDocument(),
    )
    expect(sourcesButton()).toHaveFocus()
  })
})

describe('AnswerProvenance edge cases in the new look', () => {
  beforeEach(() => {
    document.documentElement.dataset.look = 'next'
  })
  afterEach(() => {
    delete document.documentElement.dataset.look
  })

  const renderWith = (claims: NonNullable<ChatMessage['sources']>['claims']) =>
    render(
      <TooltipProvider>
        <AnswerProvenance
          message={{ ...message, sources: { declared: true, claims } }}
          citations={{ onOpen: vi.fn() }}
        />
      </TooltipProvider>,
    )

  it('keeps sources without a verdict out of the used group', async () => {
    const user = userEvent.setup()
    renderWith([{ kind: 'table', ref: 'legacy_orders' }])
    await user.click(screen.getByRole('button', { name: /1 source/ }))
    const list = await screen.findByRole('dialog', { name: 'Sources' })
    expect(list).not.toHaveTextContent('Used to answer')
    expect(list).toHaveTextContent('Named in the answer')
  })

  it('shows assumptions alone when no sources were named', () => {
    renderWith([{ kind: 'assumption', ref: 'EUR at the order date' }])
    expect(screen.getByRole('button', { name: /1 assumption/ })).toBeInTheDocument()
    expect(screen.queryByText(/sources?/)).not.toBeInTheDocument()
  })
})

describe('AnswerProvenance in the classic look', () => {
  it('keeps the source chips', () => {
    renderProvenance()
    expect(screen.queryByRole('button', { name: /2 sources/ })).not.toBeInTheDocument()
    expect(screen.getByText('orders')).toBeInTheDocument()
  })
})
