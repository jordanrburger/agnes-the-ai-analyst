import { act, fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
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
      citations: [{ file_id: 'source', revision: 'revision', line: 4, quote: 'Exact source row' }],
    },
  ],
}

it('fetches in the browser, removes an old result on refresh, and discards a late response after hiding', async () => {
  const read = vi.fn<ReadPrivateDocumentQuery>().mockResolvedValueOnce(result)
  render(<PrivateDocumentAnswers chatId="chat" parts={[part]} read={read} />)
  expect(read).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('button', { name: 'Show private result' }))
  expect(await screen.findByText('Protected supplier')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Source rows (1)' }))
  expect(screen.getByText('Exact source row')).toBeInTheDocument()
  expect(read.mock.calls[0]?.slice(0, 2)).toEqual(['chat', 'collection'])
  read.mockResolvedValueOnce({ status: 'incomplete', items: [], reason: 'scope_unavailable' })
  fireEvent.click(screen.getByRole('button', { name: 'Refresh result' }))
  expect(screen.queryByText('Protected supplier')).toBeNull()
  expect(await screen.findByText(/could not verify a complete answer/)).toHaveAttribute(
    'role',
    'status',
  )
  let resolve: ((answer: typeof result) => void) | undefined
  read.mockImplementationOnce(
    () =>
      new Promise((reply) => {
        resolve = reply
      }),
  )
  fireEvent.click(screen.getByRole('button', { name: 'Show private result' }))
  fireEvent.blur(window)
  await act(async () => {
    resolve?.(result)
  })
  expect(screen.queryByText('Exact source row')).toBeNull()
  expect(screen.getByRole('status')).toHaveTextContent('Result hidden')
})
