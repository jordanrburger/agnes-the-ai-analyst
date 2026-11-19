import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Computer } from './model'
import { SitesSection } from './SitesSection'

const COMPUTER = {
  id: 'c1',
  name: 'My computer',
  status: 'running',
  is_default: true,
  browser: true,
  allowed_sites: ['https://docs.example.com'],
} as Computer

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('SitesSection', () => {
  it('opens Add an allowed site with the blocked site filled in and saves only on Add site', async () => {
    const bodies: unknown[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_url: string, init?: RequestInit) => {
        bodies.push(JSON.parse(String(init?.body)))
        return new Response(JSON.stringify(COMPUTER), { status: 200 })
      }),
    )
    const done = vi.fn()
    const user = userEvent.setup()
    render(
      <QueryClientProvider client={new QueryClient()}>
        <SitesSection computer={COMPUTER} prefill="https://crm.example.com" onPrefillDone={done} />
      </QueryClientProvider>,
    )
    const dialog = await screen.findByRole('dialog', { name: 'Add an allowed site' })
    expect(within(dialog).getByRole('textbox', { name: 'Site' })).toHaveValue(
      'https://crm.example.com',
    )
    expect(bodies).toEqual([])
    await user.click(within(dialog).getByRole('button', { name: 'Add site' }))
    await waitFor(() => expect(done).toHaveBeenCalled())
    expect(bodies).toEqual([{ sites: ['https://docs.example.com', 'https://crm.example.com'] }])
  })
})
