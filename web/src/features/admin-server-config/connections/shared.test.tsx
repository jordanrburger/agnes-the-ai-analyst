import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import type { ServerConfigApi } from '../api'
import { ConnectionTestsProvider, fingerprint, TrackedConnectionCard } from './shared'

const RECORDED_AT = new Date(Date.now() - 2 * 24 * 60 * 60 * 1000).toISOString()

function renderCard(
  card: Parameters<typeof TrackedConnectionCard>[0],
  recorded: { ok: boolean; fingerprint: string; stale?: boolean },
) {
  const client = {
    connectionTests: vi.fn().mockResolvedValue({
      results: {
        'card-x': { ...recorded, text: 'Worked.', at: RECORDED_AT, by: 'Dana' },
      },
    }),
    recordConnectionTest: vi.fn().mockResolvedValue(undefined),
  } as unknown as ServerConfigApi
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ConnectionTestsProvider client={client}>
        <TrackedConnectionCard {...card} />
      </ConnectionTestsProvider>
    </QueryClientProvider>,
  )
}

const base = {
  id: 'card-x',
  title: 'Slack',
  about: 'Slack.',
  ready: true,
  fields: [{ label: 'Address', value: 'https://a.example.com', onSave: vi.fn() }],
}

describe('TrackedConnectionCard', () => {
  it('shows the last passing test for the same settings', async () => {
    const config = fingerprint(['https://a.example.com'], [])
    renderCard(
      { ...base, status: { tone: 'off', text: 'Not tested' } },
      { ok: true, fingerprint: config },
    )
    expect(await screen.findByText('Working')).toBeInTheDocument()
    expect(screen.getByText('checked 2 days ago by Dana')).toBeInTheDocument()
  })

  it('lets a live problem win over an old passing test', async () => {
    const config = fingerprint(['https://a.example.com'], [])
    renderCard(
      { ...base, status: { tone: 'bad', text: 'Account out of credit' } },
      { ok: true, fingerprint: config },
    )
    expect(await screen.findByText('Account out of credit')).toBeInTheDocument()
    expect(screen.queryByText('Working')).toBeNull()
  })

  it('ignores a passing test once something in its area was saved after it, like a new key', async () => {
    const config = fingerprint(['https://a.example.com'], [])
    renderCard(
      { ...base, status: { tone: 'off', text: 'Not tested' } },
      { ok: true, fingerprint: config, stale: true },
    )
    expect(await screen.findByText('Not tested')).toBeInTheDocument()
    expect(screen.queryByText('Working')).toBeNull()
  })

  it('ignores a result recorded for other settings', async () => {
    renderCard(
      { ...base, status: { tone: 'off', text: 'Not tested' } },
      { ok: true, fingerprint: fingerprint(['https://old.example.com'], []) },
    )
    expect(await screen.findByText('Not tested')).toBeInTheDocument()
    expect(screen.queryByText('Working')).toBeNull()
  })
})
