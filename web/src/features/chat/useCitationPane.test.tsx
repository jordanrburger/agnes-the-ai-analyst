import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import type { ChatApi } from './api'
import { useCitationPane } from './useCitationPane'
import { useSidePane } from './useSidePane'

const client: Pick<ChatApi, 'citation'> = {
  citation: () => new Promise(() => undefined),
}

function Harness() {
  const sidePane = useSidePane()
  const pane = useCitationPane(client, 'chat-1', sidePane)
  return (
    <>
      <button
        type="button"
        onClick={() => pane.open({ kind: 'table', ref: 'orders', verified: null }, 'm1:0')}
      >
        orders
      </button>
      {pane.claim && (
        <button type="button" onClick={pane.close}>
          Close
        </button>
      )}
    </>
  )
}

describe('useCitationPane', () => {
  it('gives focus back to the source chip when the pane closes', async () => {
    render(
      <QueryClientProvider client={new QueryClient()}>
        <Harness />
      </QueryClientProvider>,
    )
    await userEvent.click(screen.getByRole('button', { name: 'orders' }))
    await userEvent.click(screen.getByRole('button', { name: 'Close' }))
    expect(screen.getByRole('button', { name: 'orders' })).toHaveFocus()
  })
})
