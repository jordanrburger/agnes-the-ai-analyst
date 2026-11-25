import { act, fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { ApiError } from '../../api/errors'
import type { ToolPart } from './model'
import { PrivateDocumentAnswers, type ReadPrivateDocumentQuery } from './PrivateDocumentAnswers'

const part: ToolPart = {
  type: 'tool',
  tool: 'mcp__agnes__collections_exhaustive_query',
  tool_use_id: 'call',
  state: 'output-available',
  args: {
    collection_id: 'collection',
    operation: 'list',
    table: 'invoices',
    field: 'supplier',
    key: 'id',
  },
  result: { render: 'private_document_query', status: 'awaiting_reader' },
}
const result = {
  status: 'complete' as const,
  items: [
    {
      values: ['Protected supplier'],
      citations: [
        {
          file_id: 'source',
          filename: 'Invoices.xlsx',
          revision: 'revision',
          line: 4,
          quote: 'Exact source row',
          sheet: 'Faktury 2026',
          cells: ['A4', 'C4', 'E4', 'H4'],
          source_sha256: '0123456789abcdef'.repeat(4),
          source_url: 'https://docs.example.org/invoices',
        },
        {
          file_id: 'fallback-source',
          revision: 'fallback-revision',
          line: 6,
          quote: 'Second source row',
          sheet: 'No cells',
          cells: [],
        },
      ],
    },
  ],
}

it('fetches in the browser, removes an old result on refresh, and discards a late response after hiding', async () => {
  const read = vi.fn<ReadPrivateDocumentQuery>().mockResolvedValueOnce(result)
  const filtered = {
    ...part,
    args: {
      ...part.args,
      additional_collection_ids: null,
      where_field: 'campaign_name',
      where_values: ['Horizon'],
    },
  }
  render(
    <PrivateDocumentAnswers
      chatId="chat"
      parts={[filtered]}
      read={read}
      question="Which suppliers worked on Campaign Horizon?"
    />,
  )
  expect(read).not.toHaveBeenCalled()
  expect(screen.getByText(/Selected by campaign_name/)).toBeInTheDocument()
  const names = screen.getByRole('textbox', { name: 'Selected names' })
  expect(names).toHaveValue('')
  const confirm = () => screen.getByRole('button', { name: 'Confirm names and show result' })
  expect(confirm()).toHaveAttribute('aria-disabled', 'true')
  fireEvent.click(confirm())
  expect(read).not.toHaveBeenCalled()
  fireEvent.change(names, { target: { value: 'Campaign Horizon' } })
  const status = screen.getByRole('status')
  const show = confirm()
  show.focus()
  fireEvent.click(show)
  expect(show).toHaveFocus()
  expect(show).toHaveAttribute('aria-disabled', 'true')
  expect(status).toHaveTextContent('Checking access')
  fireEvent.click(show)
  expect(read).toHaveBeenCalledTimes(1)
  expect(await screen.findByText('Protected supplier')).toBeInTheDocument()
  expect(screen.getByRole('list', { name: 'Selected values for campaign_name' })).toHaveTextContent(
    'Campaign Horizon',
  )
  expect(status).toHaveTextContent('Private result shown.')
  fireEvent.click(screen.getByRole('button', { name: 'Source rows (2)' }))
  expect(screen.getByText('Exact source row')).toBeInTheDocument()
  expect(
    screen.getByText(
      /Invoices.xlsx · Sheet Faktury 2026 · cells A4, C4, E4, H4 · revision revision/,
    ),
  ).toBeInTheDocument()
  expect(
    screen.getByText(/Sheet No cells · line 6 · revision fallback-revision/),
  ).toBeInTheDocument()
  expect(
    screen.getByRole('link', { name: /^Open Invoices\.xlsx\(opens in a new tab\)$/ }),
  ).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'File checksum (SHA-256) for Invoices.xlsx' }))
  expect(screen.getByText('0123456789abcdef'.repeat(4))).toBeInTheDocument()
  expect(read.mock.calls[0]?.slice(0, 2)).toEqual(['chat', 'collection'])
  expect(read.mock.calls[0]?.[2]).toMatchObject({
    query: { where_field: 'campaign_name', where_values: ['Campaign Horizon'] },
    additional_collection_ids: undefined,
  })
  read.mockResolvedValueOnce({ status: 'incomplete', items: [], reason: 'scope_unavailable' })
  fireEvent.click(screen.getByRole('button', { name: 'Refresh result' }))
  expect(screen.queryByText('Protected supplier')).toBeNull()
  expect(screen.queryByRole('list', { name: 'Selected values for campaign_name' })).toBeNull()
  expect(await screen.findByText(/This result is unavailable/)).toHaveAttribute('role', 'status')
  let resolve: ((answer: typeof result) => void) | undefined
  read.mockImplementationOnce(
    () =>
      new Promise((reply) => {
        resolve = reply
      }),
  )
  fireEvent.click(confirm())
  fireEvent.blur(window)
  await act(async () => {
    resolve?.(result)
  })
  expect(screen.queryByText('Exact source row')).toBeNull()
  expect(screen.getByRole('status')).toHaveTextContent('Result hidden')
})

const selection = {
  calculation_id: 'invoice_total',
  calculation_revision: 'a'.repeat(64),
  where_values: ['Horizon'],
}
const named = {
  ...part,
  tool: 'mcp__agnes__collections_prepare_calculation',
  args: { collection_id: 'collection', ...selection },
  result: { render: 'private_approved_document_calculation', status: 'awaiting_reader' },
}

it('requires a reader action and sends only the confirmed names and approved revision', async () => {
  const invalid = {
    ...named,
    tool_use_id: 'invalid',
    args: { ...named.args, additional_collection_ids: ['unapproved'] },
  }
  const read = vi.fn<ReadPrivateDocumentQuery>().mockResolvedValue({
    ...result,
    items: result.items.map((item) => ({
      ...item,
      values: ['["Campaign Horizon · East","European Union"]', 'Protected supplier'],
      record_key_parts: ['Campaign Horizon · East', 'European Union'],
    })),
  })
  render(
    <PrivateDocumentAnswers
      chatId="chat"
      parts={[named, invalid]}
      read={read}
      question="What is the total for Campaign Horizon?"
    />,
  )
  expect(read).not.toHaveBeenCalled()
  expect(screen.getByText('Approved calculation')).toBeInTheDocument()
  expect(screen.queryByText('invoice_total')).toBeNull()
  const names = screen.getByRole('textbox', { name: 'Selected names' })
  expect(names).toHaveValue('')
  expect(screen.getByText(/What is the total for Campaign Horizon/)).toBeInTheDocument()
  fireEvent.change(names, { target: { value: 'Campaign Horizon' } })
  expect(read).not.toHaveBeenCalled()
  const confirm = screen.getByRole('button', { name: 'Confirm names and show result' })
  confirm.focus()
  fireEvent.click(confirm)
  expect(confirm).toHaveFocus()
  expect(confirm).toHaveAttribute('aria-disabled', 'true')
  expect(read.mock.calls[0]?.slice(0, 3)).toEqual([
    'chat',
    'collection',
    { ...selection, where_values: ['Campaign Horizon'] },
  ])
  const keyValue = await screen.findByText('Campaign Horizon · East')
  const marketValue = screen.getByText('European Union')
  expect(keyValue).toHaveRole('listitem')
  expect(marketValue).toHaveRole('listitem')
  expect(keyValue.closest('ul')).toContainElement(marketValue)
  expect(screen.getByText('Protected supplier')).toBeInTheDocument()
  expect(
    screen.queryByText('["Campaign Horizon · East","European Union"]', { exact: false }),
  ).toBeNull()
  expect(screen.getByRole('list', { name: 'Calculated for' })).toHaveTextContent('Campaign Horizon')
  names.focus()
  fireEvent.change(names, { target: { value: 'Horizon' } })
  expect(names).toHaveFocus()
  expect(screen.queryByText('Campaign Horizon · East')).toBeNull()
  expect(screen.getByRole('status')).toHaveTextContent('Result cleared')
  expect(read).toHaveBeenCalledTimes(1)
})

it('prefills a complete name explicitly quoted in the question', () => {
  const read = vi.fn<ReadPrivateDocumentQuery>()
  render(
    <PrivateDocumentAnswers
      chatId="chat"
      parts={[named]}
      read={read}
      question="Jaký je součet pro „Horizon“?"
    />,
  )
  expect(screen.getByRole('textbox', { name: 'Selected names' })).toHaveValue('Horizon')
  expect(read).not.toHaveBeenCalled()
})

it('leaves a name absent from the question blank and withholds an unverifiable selection', async () => {
  const read = vi.fn<ReadPrivateDocumentQuery>().mockResolvedValue({
    status: 'incomplete',
    items: [],
    reason: 'missing_evidence_filter_value',
  })
  render(
    <PrivateDocumentAnswers
      chatId="chat"
      parts={[named]}
      read={read}
      question="What is the total for Granite?"
    />,
  )
  const names = screen.getByRole('textbox', { name: 'Selected names' })
  const confirm = () => screen.getByRole('button', { name: 'Confirm names and show result' })
  expect(names).toHaveValue('')
  expect(confirm()).toHaveAttribute('aria-disabled', 'true')
  fireEvent.click(confirm())
  expect(read).not.toHaveBeenCalled()
  const tooManyNames = Array.from({ length: 33 }, (_, index) => `Campaign ${index}`).join('\n')
  fireEvent.change(names, { target: { value: tooManyNames } })
  expect(names).toHaveValue(tooManyNames)
  expect(names).toHaveAttribute('aria-invalid', 'true')
  fireEvent.click(confirm())
  expect(read).not.toHaveBeenCalled()
  fireEvent.change(names, { target: { value: 'Granite\nCampaign Horizon' } })
  fireEvent.click(confirm())
  expect(await screen.findByText(/could not verify every selected name/)).toHaveAttribute(
    'role',
    'status',
  )
  expect(screen.queryByRole('button', { name: /Source rows/ })).toBeNull()
})

it('returns focus when a private result is hidden or expires', async () => {
  vi.useFakeTimers()
  try {
    const read = vi.fn<ReadPrivateDocumentQuery>().mockResolvedValue(result)
    render(<PrivateDocumentAnswers chatId="chat" parts={[part]} read={read} />)
    const show = screen.getByRole('button', { name: 'Show private result' })
    await act(async () => {
      fireEvent.click(show)
    })
    const hide = screen.getByRole('button', { name: 'Hide result' })
    hide.focus()
    fireEvent.click(hide)
    expect(show).toHaveFocus()
    await act(async () => {
      fireEvent.click(show)
    })
    screen.getByRole('button', { name: 'Source rows (2)' }).focus()
    act(() => {
      vi.advanceTimersByTime(30_000)
    })
    expect(show).toHaveFocus()
    expect(screen.queryByText('Protected supplier')).toBeNull()
  } finally {
    vi.useRealTimers()
  }
})

it('announces empty, unsupported and unavailable results without exposing server details', async () => {
  const read = vi
    .fn<ReadPrivateDocumentQuery>()
    .mockResolvedValueOnce({ status: 'complete', items: [] })
    .mockResolvedValueOnce({ status: 'incomplete', items: [], reason: 'unsupported_document' })
    .mockRejectedValueOnce(new ApiError('Private server detail', 401))
    .mockRejectedValueOnce(new ApiError('Private server detail', 403))
    .mockRejectedValueOnce(new ApiError('Private server detail', 404))
    .mockRejectedValueOnce(new ApiError('Private server detail', 503))
  render(<PrivateDocumentAnswers chatId="chat" parts={[part]} read={read} />)
  const status = screen.getByRole('status')
  for (const message of [
    'No matching records.',
    'Some documents cannot support a complete calculation.',
    'Your session expired.',
    'This result is unavailable.',
    'This result is unavailable.',
    'The result could not be loaded. Try again.',
  ]) {
    await act(async () => {
      fireEvent.click(
        screen.getByRole('button', { name: /^(Show private result|Refresh result)$/ }),
      )
    })
    expect(status).toHaveTextContent(message)
    expect(status).not.toHaveTextContent('Private server detail')
  }
})
