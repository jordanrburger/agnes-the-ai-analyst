import { TooltipProvider } from '@keboola/design'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { AnswerProvenance } from './AnswerProvenance'
import type { ChatMessage, SourceClaim } from './model'

const assumption: SourceClaim = {
  kind: 'assumption',
  ref: 'EUR at the order date',
  origin: 'judgment',
}

const claims: SourceClaim[] = [
  { kind: 'table', ref: 'orders', verified: true },
  { kind: 'table', ref: 'legacy_orders' },
  { kind: 'table', ref: 'fx_rates_daily', verified: false },
  assumption,
]

const messageWith = (list: SourceClaim[]): ChatMessage => ({
  id: 'm1',
  role: 'assistant',
  parts: [{ type: 'text', text: 'Net revenue grew 9% on Q2.' }],
  sources: { declared: true, claims: list },
})

const renderProvenance = (list = claims) => {
  const onOpen = vi.fn()
  render(
    <TooltipProvider>
      <AnswerProvenance message={messageWith(list)} citations={{ onOpen }} />
    </TooltipProvider>,
  )
  return onOpen
}

const line = () => screen.getByRole('button', { name: /sources?|assumptions?/ })
const list = () => screen.queryByRole('dialog', { name: 'Sources' })

describe('AnswerProvenance in the new look', () => {
  beforeEach(() => {
    document.documentElement.dataset.look = 'next'
  })
  afterEach(() => {
    delete document.documentElement.dataset.look
  })

  it('groups sources by whether a tool used them', async () => {
    const user = userEvent.setup()
    renderProvenance()
    await user.click(line())
    const groups = within(await screen.findByRole('dialog', { name: 'Sources' }))
    expect(
      within(groups.getByRole('region', { name: 'Used to answer' })).getAllByRole('link'),
    ).toHaveLength(1)
    expect(groups.getByRole('region', { name: 'Named in the answer' })).toHaveTextContent(
      'Legacy orders',
    )
    expect(
      groups.getByRole('region', { name: 'Named in the answer, not checked' }),
    ).toHaveTextContent('FX rates daily')
    expect(groups.getByRole('region', { name: 'Assumptions' })).toHaveTextContent(
      'EUR at the order date',
    )
  })

  it('folds the answer card basis into the one line and its list', async () => {
    const user = userEvent.setup()
    render(
      <TooltipProvider>
        <AnswerProvenance
          message={{
            ...messageWith([{ kind: 'table', ref: 'orders', verified: true }]),
            sources: {
              declared: true,
              claims: [{ kind: 'table', ref: 'orders', verified: true }],
              card: {
                label: 'Revenue',
                value: '1.42M EUR',
                change: null,
                period: 'October 2026',
                compare: 'September 2026',
                filters: [{ text: 'paid orders only', origin: 'judgment' }],
                headline: null,
                data_as_of: null,
              },
            },
          }}
          citations={{ onOpen: vi.fn() }}
        />
      </TooltipProvider>,
    )
    expect(line()).toHaveTextContent('1 source')
    expect(line()).toHaveTextContent('1 assumption · 1 on own judgment')
    await user.click(line())
    const groups = within(await screen.findByRole('dialog', { name: 'Sources' }))
    expect(groups.getByRole('region', { name: 'Based on' })).toHaveTextContent(
      'October 2026 · compared with September 2026',
    )
    expect(groups.getByRole('region', { name: 'Assumptions' })).toHaveTextContent(
      'paid orders only',
    )
  })

  it('opens a source in the side panel and closes the list', async () => {
    const user = userEvent.setup()
    const onOpen = renderProvenance()
    await user.click(line())
    const used = within(await screen.findByRole('dialog', { name: 'Sources' }))
    await user.click(used.getByRole('link', { name: /^Orders/ }))
    expect(onOpen).toHaveBeenCalledWith({ kind: 'table', ref: 'orders', verified: true }, 'm1:0')
    await waitFor(() => expect(list()).not.toBeInTheDocument())
  })

  it('closes on a second click of the line', async () => {
    const user = userEvent.setup()
    renderProvenance()
    await user.click(line())
    await screen.findByRole('dialog', { name: 'Sources' })
    await user.click(line())
    await waitFor(() => expect(list()).not.toBeInTheDocument())
  })

  it('takes keyboard focus into the list and gives it back on Escape', async () => {
    const user = userEvent.setup()
    renderProvenance()
    line().focus()
    await user.keyboard('{Enter}')
    const dialog = await screen.findByRole('dialog', { name: 'Sources' })
    await waitFor(() => expect(dialog.contains(document.activeElement)).toBe(true))
    await user.keyboard('{Escape}')
    await waitFor(() => expect(list()).not.toBeInTheDocument())
    expect(line()).toHaveFocus()
  })

  it('offers the assumptions when no source was named', () => {
    renderProvenance([assumption])
    expect(line()).toHaveAccessibleName(/1 assumption/)
  })
})

describe('AnswerProvenance in the classic look', () => {
  it('keeps the source chips', () => {
    renderProvenance()
    expect(screen.queryByRole('dialog', { name: 'Sources' })).not.toBeInTheDocument()
    expect(screen.getByText('Orders')).toBeInTheDocument()
  })
})
