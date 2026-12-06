import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { AgentsListApi } from './api'
import { Transcript } from './Transcript'

const reply = '{"customer_id": "abc123"}'

const client = {
  transcript: async () => ({
    scope: 'full',
    messages: [{ id: 'm1', role: 'assistant', parts: [{ type: 'text', text: reply }] }],
    next_cursor: null,
  }),
} as unknown as AgentsListApi

describe('a run transcript', () => {
  it('shows a reply as the agent wrote it, field names included', async () => {
    render(
      <QueryClientProvider client={new QueryClient()}>
        <Transcript client={client} slug="helper" runId="r1" />
      </QueryClientProvider>,
    )
    expect(await screen.findByText(/customer_id/)).toBeTruthy()
    expect(screen.getByText(/abc123/).textContent).toContain('customer_id')
  })
})
