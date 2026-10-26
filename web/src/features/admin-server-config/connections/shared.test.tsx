import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { READ_ONLY_REASON } from '../access'
import type { ServerConfigApi } from '../api'
import {
  ConnectionTestsProvider,
  EditProvider,
  fingerprint,
  TrackedConnectionCard,
  WriteControls,
} from './shared'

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

  it('ignores a passing test once its connection was saved after it, like a new key', async () => {
    const config = fingerprint(['https://a.example.com'], [])
    renderCard(
      { ...base, status: { tone: 'off', text: 'Not tested' } },
      { ok: true, fingerprint: config, stale: true },
    )
    expect(await screen.findByText('Not tested')).toBeInTheDocument()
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

describe('read-only server configuration', () => {
  const key = { label: 'Client secret', stored: true, onSave: vi.fn(), onRemove: vi.fn() }
  const switchOff = (
    <WriteControls>
      <button type="button">Switch sign-in off</button>
    </WriteControls>
  )

  function renderCard(
    canEdit: boolean,
    card: Partial<Parameters<typeof TrackedConnectionCard>[0]>,
  ) {
    const client = {
      connectionTests: vi.fn().mockResolvedValue({ results: {} }),
      recordConnectionTest: vi.fn().mockResolvedValue(undefined),
    } as unknown as ServerConfigApi
    render(
      <QueryClientProvider client={new QueryClient()}>
        <EditProvider value={canEdit}>
          <ConnectionTestsProvider client={client}>
            <TrackedConnectionCard
              {...base}
              status={{ tone: 'ok', text: 'Working' }}
              defaultOpen
              {...card}
            />
          </ConnectionTestsProvider>
        </EditProvider>
      </QueryClientProvider>,
    )
  }

  it('shows the address as a fact and offers no way to change it or the key', async () => {
    renderCard(false, { keyField: key })
    expect(await screen.findByText('https://a.example.com')).toBeInTheDocument()
    expect(screen.queryByRole('textbox')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Save' })).toBeNull()
    expect(screen.queryByRole('button', { name: /key/i })).toBeNull()
    expect(screen.getByText(READ_ONLY_REASON)).toBeInTheDocument()
  })

  it('leaves a key that admins keep editable', async () => {
    renderCard(false, { keyField: key, adminKeys: true })
    expect(await screen.findByRole('button', { name: 'Replace key' })).toBeInTheDocument()
    expect(screen.queryByText(READ_ONLY_REASON)).toBeNull()
  })

  it('disables the controls it wraps and says why', async () => {
    renderCard(false, { note: switchOff })
    expect(await screen.findByRole('button', { name: 'Switch sign-in off' })).toBeDisabled()
    expect(screen.getByText(READ_ONLY_REASON)).toBeInTheDocument()
  })

  it('leaves the controls alone when the viewer can edit', async () => {
    renderCard(true, { note: switchOff })
    expect(await screen.findByRole('button', { name: 'Switch sign-in off' })).toBeEnabled()
    expect(screen.queryByText(READ_ONLY_REASON)).toBeNull()
  })
})
