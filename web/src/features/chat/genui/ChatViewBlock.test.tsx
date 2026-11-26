import { TooltipProvider } from '@keboola/design'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ChatViewBlock } from './ChatViewBlock'
import { ViewHostProvider, type ViewHost } from './viewContextProvider'
import { markViewContextSent, pendingViewContext, resetViewStateForTests } from './viewState'

const source = (blocks: unknown[]) => JSON.stringify({ title: 'Hosting', blocks })

const show = (json: string, host: Partial<ViewHost> = {}) => {
  const onAsk = vi.fn()
  render(
    <TooltipProvider>
      <ViewHostProvider host={{ chatId: 'chat-1', messageId: 'msg_1', onAsk, ...host }}>
        <ChatViewBlock source={json} />
      </ViewHostProvider>
    </TooltipProvider>,
  )
  return onAsk
}

beforeEach(() => {
  resetViewStateForTests()
  window.localStorage.clear()
})

describe('ChatViewBlock', () => {
  it('ticks a checklist item, keeps it, and reports it to the next message', async () => {
    const json = source([
      {
        type: 'checklist',
        id: 'todo',
        title: 'Before Thursday',
        items: [
          { id: 'a', label: 'Draft' },
          { id: 'b', label: 'Send' },
        ],
      },
    ])
    show(json)
    expect(screen.getByText(/^0 of 2 done/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('checkbox', { name: 'Draft' }))
    expect(screen.getByText(/^1 of 2 done/)).toBeInTheDocument()
    expect(pendingViewContext('chat-1')).toEqual({
      title: 'Hosting',
      state: '“Before Thursday”: ticked 1 of 2 (“Draft”)',
    })
    markViewContextSent('chat-1')
    expect(pendingViewContext('chat-1')).toBeNull()
    expect(
      Object.keys(window.localStorage).some((key) => key.startsWith('agnes.view.chat-1.')),
    ).toBe(true)
  })

  it('sends the choice in one click and marks it chosen', async () => {
    const onAsk = show(
      source([
        {
          type: 'compare',
          id: 'host',
          options: [
            { id: 'a', name: 'Artifact' },
            { id: 'b', name: 'Data app' },
          ],
          choose: { label: 'Go with {choice}', prompt: 'Use {choice} for the dashboard.' },
        },
      ]),
    )
    await userEvent.click(screen.getAllByRole('button', { name: 'Choose Data app' })[0]!)
    expect(onAsk).toHaveBeenCalledWith('Use Data app for the dashboard.')
    expect(screen.getAllByRole('button', { name: 'Chosen Data app' }).length).toBeGreaterThan(0)
  })

  it('shows the choice already sent in the conversation on any device', () => {
    show(
      source([
        {
          type: 'compare',
          id: 'host',
          options: [
            { id: 'a', name: 'Artifact' },
            { id: 'b', name: 'Data app' },
          ],
          choose: { label: 'Go with {choice}', prompt: 'Use {choice} for the dashboard.' },
        },
        {
          type: 'actions',
          items: [{ kind: 'ask', label: 'Plan it', prompt: 'Plan the rollout.' }],
        },
      ]),
      { replied: 'Use Data app for the dashboard.\u0000Use Artifact for the dashboard.' },
    )
    expect(screen.getAllByRole('button', { name: 'Chosen Artifact' }).length).toBeGreaterThan(0)
    expect(screen.getAllByRole('button', { name: 'Choose Data app' }).length).toBeGreaterThan(0)
  })

  it('fills a follow-up with the choice made in the conversation', async () => {
    const onAsk = show(
      source([
        {
          type: 'compare',
          id: 'host',
          options: [
            { id: 'a', name: 'Artifact' },
            { id: 'b', name: 'Data app' },
          ],
          choose: { label: 'Go with {choice}', prompt: 'Use {choice} for the dashboard.' },
        },
        {
          type: 'actions',
          items: [{ kind: 'ask', label: 'Plan it', prompt: 'Plan the {host} rollout.' }],
        },
      ]),
      { replied: 'Use Data app for the dashboard.' },
    )
    await userEvent.click(screen.getByRole('button', { name: 'Plan it' }))
    expect(onAsk).toHaveBeenCalledWith(expect.stringContaining('Plan the Data app rollout.'))
  })

  it('sends each choice without repeating the pick as context', async () => {
    const onAsk = show(
      source([
        {
          type: 'compare',
          id: 'host',
          options: [
            { id: 'a', name: 'Artifact' },
            { id: 'b', name: 'Data app' },
          ],
          choose: { label: 'Go with {choice}', prompt: 'Use {choice} for the dashboard.' },
        },
      ]),
    )
    await userEvent.click(screen.getAllByRole('button', { name: 'Choose Data app' })[0]!)
    await userEvent.click(screen.getAllByRole('button', { name: 'Choose Artifact' })[0]!)
    expect(onAsk.mock.calls.map((call) => call[0])).toEqual([
      'Use Data app for the dashboard.',
      'Use Artifact for the dashboard.',
    ])
  })

  it('narrows a table with a control and says how many rows match', async () => {
    show(
      source([
        {
          type: 'control',
          id: 'region',
          label: 'Region',
          kind: 'segmented',
          field: 'region',
          options: [
            { label: 'All', value: null },
            { label: 'CZ', value: 'CZ' },
          ],
        },
        {
          type: 'table',
          title: 'Revenue',
          columns: [{ key: 'region' }, { key: 'revenue', kind: 'number' }],
          rows: [
            { region: 'CZ', revenue: 10 },
            { region: 'DE', revenue: 20 },
          ],
        },
      ]),
    )
    expect(screen.getByText('2 rows')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('radio', { name: 'CZ' }))
    expect(screen.getByText('1 of 2 rows')).toBeInTheDocument()
    const table = screen.getByRole('table')
    expect(within(table).queryByText('DE')).not.toBeInTheDocument()
  })

  it('blocks actions while an answer is running and never sends', async () => {
    const onAsk = show(
      source([
        { type: 'actions', items: [{ kind: 'ask', label: 'Why?', prompt: 'Why did it dip?' }] },
      ]),
      { askBlockedReason: 'Wait for Agnes to finish this answer' },
    )
    await userEvent.click(screen.getByRole('button', { name: 'Why?' }))
    expect(onAsk).not.toHaveBeenCalled()
  })

  it('falls back to a quiet note when the view is not valid', () => {
    show('{"blocks": "nope"}')
    expect(screen.getByText("This part of the answer couldn't be drawn.")).toBeInTheDocument()
  })

  it('shows an empty table without search or export', () => {
    show(
      source([
        {
          type: 'table',
          title: 'Orders',
          search: true,
          columns: [{ key: 'id', label: 'Order' }],
          rows: [],
        },
      ]),
    )
    expect(screen.getByRole('region', { name: 'Orders' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /expand/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('searchbox')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Copy rows' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Download CSV' })).not.toBeInTheDocument()
  })

  it('tells the reader when part of a view was left out', () => {
    show(
      source([
        { type: 'note', text: 'Kept' },
        { type: 'metrics', items: 'not a list' },
      ]),
    )
    expect(screen.getByText('Kept')).toBeInTheDocument()
    expect(screen.getByText("1 part of this view couldn't be shown.")).toBeInTheDocument()
  })
  it('never offers a view without a chat as context for a new chat', async () => {
    show(source([{ type: 'checklist', id: 'todo', items: [{ id: 'a', label: 'Draft' }] }]), {
      chatId: null,
    })
    await userEvent.click(screen.getByRole('checkbox', { name: 'Draft' }))
    expect(pendingViewContext(null)).toBeNull()
  })
  it('expands a table into a dialog and refers to a row as a chip', async () => {
    const onFocusComposer = vi.fn()
    show(
      source([
        {
          type: 'table',
          title: 'Renewals',
          columns: [
            { key: 'account', label: 'Account' },
            { key: 'renews', label: 'Renews', kind: 'date' },
            { key: 'arr', label: 'ARR', kind: 'number' },
          ],
          rows: [{ account: 'Northwind Foods', renews: '2027-01-14', arr: 48000 }],
        },
      ]),
      { onFocusComposer },
    )
    await userEvent.click(screen.getByRole('button', { name: 'Expand Renewals' }))
    const dialog = screen.getByRole('dialog')
    await userEvent.click(
      within(dialog).getAllByRole('button', { name: /^Ask about Northwind Foods/ })[0]!,
    )
    expect(onFocusComposer).toHaveBeenCalled()
    expect(pendingViewContext('chat-1')).toEqual({
      title: 'Northwind Foods in Renewals',
      state: expect.stringMatching(/^Renews: .+2027, ARR: 48,000$/),
    })
  })
  it('filters a table by a field it does not show', async () => {
    show(
      source([
        {
          type: 'control',
          id: 'owner',
          label: 'Owner',
          kind: 'segmented',
          field: 'owner',
          options: [
            { label: 'All', value: null },
            { label: 'Jana', value: 'Jana' },
          ],
        },
        {
          type: 'table',
          columns: [{ key: 'account', label: 'Account' }],
          rows: [
            { account: 'Northwind', owner: 'Jana' },
            { account: 'Kestrel', owner: 'Petra' },
          ],
        },
      ]),
    )
    await userEvent.click(screen.getByRole('radio', { name: 'Jana' }))
    expect(screen.getByText('1 of 2 rows')).toBeInTheDocument()
  })

  it('keeps the expanded view open when switching it to the table', async () => {
    show(
      source([
        {
          type: 'tabs',
          id: 'show',
          tabs: [
            {
              label: 'Chart',
              blocks: [
                { type: 'chart', kind: 'bar', x: 'm', series: ['v'], data: [{ m: 'Jan', v: 1 }] },
              ],
            },
            {
              label: 'Table',
              blocks: [
                {
                  type: 'table',
                  title: 'Rows',
                  columns: [{ key: 'm' }, { key: 'v' }],
                  rows: [{ m: 'Jan', v: 1 }],
                },
              ],
            },
          ],
        },
      ]),
    )
    await userEvent.click(screen.getAllByRole('button', { name: /^Expand/ })[0]!)
    const dialog = screen.getByRole('dialog')
    await userEvent.click(within(dialog).getByRole('radio', { name: 'Table' }))
    expect(screen.getByRole('dialog')).toBeInTheDocument()
    expect(within(screen.getByRole('dialog')).getByText('Rows')).toBeInTheDocument()
  })
})
