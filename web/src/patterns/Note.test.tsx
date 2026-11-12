import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { Note } from './Note'

describe('Note', () => {
  it('keeps the technical details folded and retries once', async () => {
    const retry = vi.fn()
    const { container } = render(
      <Note
        tone="neutral"
        icon="danger"
        details={{ summary: 'Technical details', body: 'engine_error: 503' }}
        actions={[{ label: 'Retry', onClick: retry }]}
      >
        It could not answer.
      </Note>,
    )
    const details = container.querySelector('details')!
    expect(details.open).toBe(false)
    expect(within(details).getByText('engine_error: 503')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(retry).toHaveBeenCalledOnce()
  })

  it('opens a fix link where the page asks', () => {
    render(
      <Note tone="danger" actions={[{ label: 'Connect', href: '/connect', target: '_top' }]}>
        Failed
      </Note>,
    )
    expect(screen.getByRole('link', { name: 'Connect' })).toHaveAttribute('target', '_top')
  })

  it('renders its body as before when there is no heading', () => {
    const { container } = render(<Note tone="warn">Plain warning</Note>)
    expect(container.firstChild).not.toHaveClass('note--headed')
    expect(screen.getByText('Plain warning')).toBeInTheDocument()
  })

  it('leads with an icon and a heading when given one', () => {
    const { container } = render(
      <Note tone="warn" heading="Watch out for">
        Amounts are in the deal currency.
      </Note>,
    )
    expect(container.firstChild).toHaveClass('note--headed')
    expect(screen.getByText('Watch out for')).toHaveClass('note__heading')
    expect(container.querySelector('.note__icon')).toHaveAttribute('aria-hidden', 'true')
  })

  it('renders a link action as an inline text link', () => {
    render(
      <Note tone="neutral" action={{ label: 'Open it', href: '/x' }}>
        Body
      </Note>,
    )
    expect(screen.getByRole('link', { name: 'Open it' })).toHaveAttribute('href', '/x')
  })
  it('makes the first fix a button, the rest text actions, and Dismiss a close button', () => {
    let dismissed = false
    render(
      <Note
        tone="danger"
        heading="Couldn't reach Keboola"
        actions={[
          { label: 'Reconnect', href: '/connections' },
          { label: 'Try again', onClick: () => {} },
        ]}
        onDismiss={() => {
          dismissed = true
        }}
      >
        The ledger table was not reachable.
      </Note>,
    )
    expect(screen.getByRole('link', { name: 'Reconnect' }).closest('.note__actions')).not.toBeNull()
    expect(screen.getByRole('button', { name: 'Try again' })).toHaveClass('note__text-action')
    screen.getByRole('button', { name: 'Dismiss' }).click()
    expect(dismissed).toBe(true)
  })
})

describe('Note items', () => {
  const items = [
    {
      id: 'ledger',
      tone: 'danger' as const,
      title: "Close-day ledger check couldn't reach Keboola",
      action: { label: 'Reconnect Keboola', href: '/connections' },
      dismissLabel: 'Dismiss “Close-day ledger check”',
    },
    {
      id: 'accruals',
      tone: 'warn' as const,
      title: 'Friday accruals digest asked you something',
      action: { label: 'Answer', onClick: () => {} },
      dismissLabel: 'Dismiss “Friday accruals digest”',
    },
  ]

  it('exposes the role it is given on a list, as a single note does', () => {
    render(<Note role="status" items={items} />)
    expect(screen.getByRole('status')).toBeInTheDocument()
  })

  it('renders one list item per problem, each with its fix and its own close button', async () => {
    const onLedger = vi.fn()
    const onAccruals = vi.fn()
    render(
      <Note
        items={[
          { ...items[0]!, onDismiss: onLedger },
          { ...items[1]!, onDismiss: onAccruals },
        ]}
      />,
    )
    const rows = screen.getAllByRole('listitem')
    expect(rows).toHaveLength(2)
    expect(within(rows[0]!).getByRole('link', { name: 'Reconnect Keboola' })).toHaveAttribute(
      'href',
      '/connections',
    )
    expect(within(rows[1]!).getByRole('button', { name: 'Answer' })).toBeInTheDocument()
    await userEvent.click(
      within(rows[1]!).getByRole('button', { name: 'Dismiss “Friday accruals digest”' }),
    )
    expect(onAccruals).toHaveBeenCalledOnce()
    expect(onLedger).not.toHaveBeenCalled()
  })

  it('draws every fix as the borderless on-tint button', () => {
    render(<Note items={items} />)
    expect(screen.getByRole('link', { name: 'Reconnect Keboola' })).toHaveClass('note__fix')
    expect(screen.getByRole('button', { name: 'Answer' })).toHaveClass('note__fix')
  })

  it('falls back to the note dismiss label', () => {
    render(
      <Note
        dismissLabel="Hide"
        items={[{ id: 'a', tone: 'danger', title: 'Broke', onDismiss: () => {} }]}
      />,
    )
    expect(screen.getByRole('button', { name: 'Hide' })).toBeInTheDocument()
  })

  it('moves focus to the next problem when one is dismissed', async () => {
    function Harness() {
      const [shown, setShown] = useState(items)
      return (
        <Note
          items={shown.map((item) => ({
            ...item,
            onDismiss: () => setShown((all) => all.filter((x) => x.id !== item.id)),
          }))}
        />
      )
    }
    render(<Harness />)
    await userEvent.click(screen.getByRole('button', { name: 'Dismiss “Close-day ledger check”' }))
    expect(screen.getAllByRole('listitem')).toHaveLength(1)
    expect(screen.getByRole('button', { name: 'Answer' })).toHaveFocus()
  })

  it('hands focus to the next control when the last problem is dismissed', async () => {
    function Harness() {
      const [shown, setShown] = useState(items.slice(0, 1))
      return (
        <>
          <Note
            items={shown.map((item) => ({
              ...item,
              onDismiss: () => setShown([]),
            }))}
          />
          <button type="button">After</button>
        </>
      )
    }
    render(<Harness />)
    await userEvent.click(screen.getByRole('button', { name: /^Dismiss/ }))
    expect(screen.queryAllByRole('listitem')).toHaveLength(0)
    expect(screen.getByRole('button', { name: 'After' })).toHaveFocus()
  })

  it('keeps focus on the last problem while its dismissal has not removed it', async () => {
    render(
      <>
        <Note items={items.slice(0, 1).map((item) => ({ ...item, onDismiss: () => {} }))} />
        <button type="button">After</button>
      </>,
    )
    const dismiss = screen.getByRole('button', { name: /^Dismiss/ })
    await userEvent.click(dismiss)
    expect(dismiss).toHaveFocus()
    expect(screen.getByRole('button', { name: 'After' })).not.toHaveFocus()
  })

  it('takes the tint of its most severe item, each item keeping its own icon', () => {
    const { container, rerender } = render(
      <Note
        items={[
          { id: 'a', tone: 'warn', title: 'Asked you something' },
          { id: 'b', tone: 'warn', title: 'Running for 20 h' },
        ]}
      />,
    )
    expect(container.querySelector('.note')).toHaveClass('note--warn')
    rerender(<Note items={items} />)
    expect(container.querySelector('.note')).toHaveClass('note--danger')
    expect(container.querySelector('.note')).not.toHaveClass('note--neutral')
    expect(container.querySelector('.note__item--danger')).not.toBeNull()
    expect(container.querySelector('.note__item--warn')).not.toBeNull()
  })

  it('names what the close button does in a tooltip', async () => {
    render(
      <Note
        items={[
          {
            id: 'a',
            tone: 'warn',
            title: 'Asked you something',
            onDismiss: () => {},
            dismissLabel: 'Mark “Digest” as handled',
            dismissHint: 'Mark as handled',
          },
        ]}
      />,
    )
    await userEvent.hover(screen.getByRole('button', { name: 'Mark “Digest” as handled' }))
    expect((await screen.findAllByText('Mark as handled')).length).toBeGreaterThan(0)
  })
})
