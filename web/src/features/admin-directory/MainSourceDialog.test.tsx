import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { MainSourceDialog } from './MainSourceDialog'

afterEach(() => {
  vi.unstubAllGlobals()
})

const group = (count: number) => ({ count, sample: [] })

describe('MainSourceDialog', () => {
  it('asks to preview again when the directory changed since the preview', async () => {
    let previews = 0
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      const path = new URL(String(input), 'http://localhost').pathname
      const json = (body: unknown, status = 200) =>
        new Response(JSON.stringify(body), {
          status,
          headers: { 'Content-Type': 'application/json' },
        })
      if (method === 'POST' && path.endsWith('/preview')) {
        previews += 1
        return json({
          plan_id: `p${previews}`,
          source: 'hr',
          current: null,
          leaving: group(2),
          edited_leaving: group(0),
          returning: group(0),
          departures: group(0),
          primary_emails: group(0),
        })
      }
      return json(
        { detail: { code: 'main_source_plan_stale', message: 'The directory changed.' } },
        409,
      )
    })
    const queryClient = new QueryClient({ defaultOptions: { mutations: { retry: false } } })
    render(
      <QueryClientProvider client={queryClient}>
        <MainSourceDialog source="hr" current={null} onClose={() => undefined} />
      </QueryClientProvider>,
    )
    expect(await screen.findAllByText(/2 people held only by Okta/)).not.toHaveLength(0)
    await userEvent.click(screen.getByRole('button', { name: 'Make hr the main source' }))
    expect(
      await screen.findByText('Something changed since this preview. Preview again.'),
    ).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Preview again' }))
    await waitFor(() => expect(previews).toBe(2))
    expect(await screen.findByRole('button', { name: 'Make hr the main source' })).toBeEnabled()
  })

  it('says how many people the 20-person sample leaves out', async () => {
    const sample = Array.from({ length: 20 }, (_, i) => ({
      person_id: `p${i}`,
      email: `u${i}@x.com`,
    }))
    vi.stubGlobal(
      'fetch',
      async () =>
        new Response(
          JSON.stringify({
            plan_id: 'p1',
            source: 'hr',
            current: null,
            leaving: { count: 25, sample },
            edited_leaving: group(0),
            returning: group(0),
            departures: group(0),
            primary_emails: group(0),
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        ),
    )
    render(
      <QueryClientProvider client={new QueryClient()}>
        <MainSourceDialog source="hr" current={null} onClose={() => undefined} />
      </QueryClientProvider>,
    )
    expect(await screen.findByText('and 5 more people')).toBeInTheDocument()
  })
})
