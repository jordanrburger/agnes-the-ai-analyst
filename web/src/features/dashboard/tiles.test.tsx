import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { homeDashboardApi } from './api'
import { Tiles } from './Tiles'

type Client = ReturnType<typeof homeDashboardApi>

const candidates = [
  {
    artifact_id: 'a1',
    artifact_title: 'Finance pulse',
    query_name: 'revenue_mtd',
    description: 'Revenue MTD',
    pinned: true,
  },
  {
    artifact_id: 'a1',
    artifact_title: 'Finance pulse',
    query_name: 'open_receivables',
    description: 'Open receivables',
    pinned: false,
  },
]

function client(): Client {
  return {
    pins: vi.fn().mockResolvedValue({ pins: [], limit: 8 }),
    candidates: vi.fn().mockResolvedValue(candidates),
    tileData: vi.fn().mockImplementation((_id: string, name: string) =>
      Promise.resolve({
        columns: ['value', 'unit'],
        rows: [[name === 'revenue_mtd' ? 1200 : 87, name === 'revenue_mtd' ? 'EUR' : null]],
        refreshed_at: new Date().toISOString(),
      }),
    ),
  } as unknown as Client
}

function renderTiles(onTrack = vi.fn()) {
  const queries = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={queries}>
      <Tiles client={client()} brand="Agnes" onTrack={onTrack} />
    </QueryClientProvider>,
  )
  return onTrack
}

describe('Add a number', () => {
  it('shows each number’s current value and which ones are already on Home', async () => {
    renderTiles()
    await userEvent.click(await screen.findByRole('button', { name: 'Add a number' }))
    expect(await screen.findByText('€1,200')).toBeInTheDocument()
    expect(await screen.findByText('87')).toBeInTheDocument()
    expect(screen.getByText('On Home')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Pin Open receivables to Home' })).toBeEnabled()
  })

  it('asks Agnes to track what was searched for', async () => {
    const onTrack = renderTiles()
    await userEvent.click(await screen.findByRole('button', { name: 'Add a number' }))
    await userEvent.type(screen.getByRole('searchbox'), 'churn rate')
    await userEvent.click(
      await screen.findByRole('button', { name: /Ask Agnes to track “churn rate”/ }),
    )
    expect(onTrack).toHaveBeenCalledWith('Track churn rate for me')
  })
})
