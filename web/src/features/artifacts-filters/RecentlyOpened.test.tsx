import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useMemo, useState } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import {
  matchesHistory,
  retentionChoices,
  updatedSinceOpened,
  useRecentlyOpened,
} from './RecentlyOpened'
import { recentArtifactsApi, type RecentArtifact } from './recentApi'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()
const requests: { method: string; path: string }[] = []

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const NOW = new Date().toISOString()

const FINANCE: RecentArtifact = {
  artifact_id: 'fin',
  accessible: true,
  title: 'Finance handbook',
  owner_name: 'Ana Owner',
  last_opened_at: NOW,
  web_url: '/artifacts/fin',
}

const ONBOARDING: RecentArtifact = {
  artifact_id: 'onb',
  accessible: true,
  title: 'Onboarding checklist',
  owner_name: 'Dana Novák',
  last_opened_at: NOW,
  web_url: '/artifacts/onb',
}

const LOCKED: RecentArtifact = {
  artifact_id: 'gone',
  accessible: false,
  title_seen: 'Secret plan',
  last_opened_at: NOW,
}

const ROWS: RecentArtifact[] = [FINANCE, ONBOARDING, LOCKED]

const SETTINGS = {
  effective_retention_days: 90,
  server_retention_days: 90,
  user_retention_days: null,
}

let items: RecentArtifact[] = []

beforeEach(() => {
  handlers.clear()
  requests.length = 0
  items = [...ROWS]
  handlers.set('GET /api/me/recent-artifacts', () =>
    json({ items, next_cursor: null, effective_retention_days: 90, source: 'web' }),
  )
  handlers.set('GET /api/me/recent-artifacts/settings', () => json(SETTINGS))
  handlers.set('DELETE /api/me/recent-artifacts', () => {
    items = []
    return json({ deleted: 3 })
  })
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const url = new URL(req.url)
    requests.push({ method: req.method, path: url.pathname })
    const handler = handlers.get(`${req.method} ${url.pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${req.url}` }, 500)
    return handler(req)
  })
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

function Harness({ statusOn = true }: { statusOn?: boolean }) {
  const api = useMemo(
    () => recentArtifactsApi(createApiClient('csrf-test', 'http://localhost')),
    [],
  )
  const [query, setQuery] = useState('')
  const recent = useRecentlyOpened(api, true, query, setQuery, null, false, statusOn)
  return (
    <>
      <output aria-label="History count">{recent.count ?? 'none'}</output>
      <div role="group" aria-label="Find in history">
        {recent.toolbar}
      </div>
      {recent.view}
    </>
  )
}

function mount(statusOn = true) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  render(
    <QueryClientProvider client={queryClient}>
      <Harness statusOn={statusOn} />
    </QueryClientProvider>,
  )
}

describe('matchesHistory', () => {
  it('matches the title and owner of rows you can open', () => {
    expect(matchesHistory(FINANCE, 'handbook')).toBe(true)
    expect(matchesHistory(ONBOARDING, 'dana')).toBe(true)
    expect(matchesHistory(FINANCE, 'dana')).toBe(false)
    expect(matchesHistory(FINANCE, '  ')).toBe(true)
  })

  it('ignores accents and case and matches each word on its own', () => {
    expect(matchesHistory(ONBOARDING, 'novak')).toBe(true)
    expect(matchesHistory(ONBOARDING, 'checklist dana')).toBe(true)
    expect(matchesHistory(ONBOARDING, 'checklist ana-x')).toBe(false)
  })

  it('never matches the hidden title of a row you lost access to', () => {
    expect(matchesHistory(LOCKED, 'secret')).toBe(false)
    expect(matchesHistory(LOCKED, 'no longer')).toBe(false)
    expect(matchesHistory(LOCKED, '')).toBe(true)
  })
})

describe('updatedSinceOpened', () => {
  const opened = {
    artifact_id: 'a1',
    accessible: true,
    last_opened_at: '2026-11-20T10:00:00Z',
    owner_user_id: 'u-dana',
  } as RecentArtifact
  it('flags what the server says someone else changed since you last opened it', () => {
    expect(updatedSinceOpened({ ...opened, changed_since_opened: true }, 'u-me')).toBe(true)
  })
  it('ignores your own artifacts, unchanged rows, and rows you cannot open', () => {
    const changed = { ...opened, changed_since_opened: true }
    expect(updatedSinceOpened({ ...changed, owner_user_id: 'u-me' }, 'u-me')).toBe(false)
    expect(updatedSinceOpened({ ...opened, changed_since_opened: false }, 'u-me')).toBe(false)
    expect(updatedSinceOpened(opened, 'u-me')).toBe(false)
    expect(updatedSinceOpened({ ...changed, accessible: false }, 'u-me')).toBe(false)
  })
})

describe('retentionChoices', () => {
  it('offers the presets up to the longest allowed, plus that longest', () => {
    expect(retentionChoices(SETTINGS)).toEqual([7, 30, 90])
    expect(retentionChoices({ ...SETTINGS, server_retention_days: 60 })).toEqual([7, 30, 60])
    expect(retentionChoices({ ...SETTINGS, server_retention_days: 5 })).toEqual([5])
    expect(retentionChoices({ ...SETTINGS, user_retention_days: 14 })).toEqual([7, 14, 30, 90])
  })
})

describe('Recently opened', () => {
  it('marks a Final artifact only while the instance uses Draft/Final', async () => {
    items = [
      { ...FINANCE, status: 'final' },
      { ...ONBOARDING, status: null },
    ]
    mount()
    const list = await screen.findByRole('list', { name: 'Recently opened artifacts' })
    expect(within(list).getAllByText('Final')).toHaveLength(1)
    expect(within(list).queryByText('Draft')).toBeNull()
    cleanup()

    mount(false)
    const hidden = await screen.findByRole('list', { name: 'Recently opened artifacts' })
    expect(within(hidden).getAllByRole('listitem')).toHaveLength(2)
    expect(within(hidden).queryByText('Final')).toBeNull()
  })

  it('counts the history, keeps locked rows as placeholders and filters by text', async () => {
    const user = userEvent.setup()
    mount()
    const list = await screen.findByRole('list', { name: 'Recently opened artifacts' })
    expect(screen.getByLabelText('History count').textContent).toBe('3')
    expect(within(list).getAllByRole('listitem')).toHaveLength(3)
    expect(within(list).getByText('No longer available to you')).toBeTruthy()
    expect(within(list).queryByText('Secret plan')).toBeNull()
    expect(within(list).getByText('Ana Owner')).toBeTruthy()
    expect(within(list).getAllByRole('button', { name: /Remove .*from history/ })).toHaveLength(3)

    await user.type(screen.getByRole('searchbox', { name: 'Find in history' }), 'dana')
    expect(within(list).getAllByRole('listitem')).toHaveLength(1)
    expect(within(list).getByRole('link', { name: /Onboarding checklist/ })).toBeTruthy()

    await user.clear(screen.getByRole('searchbox', { name: 'Find in history' }))
    await user.type(screen.getByRole('searchbox', { name: 'Find in history' }), 'zzz')
    expect(screen.getByText('Nothing in your history matches “zzz”.')).toBeTruthy()
  })

  it('clears the history from History settings and says so', async () => {
    const user = userEvent.setup()
    mount()
    await screen.findByRole('list', { name: 'Recently opened artifacts' })
    await waitFor(() => {
      const button = screen.getByRole('button', { name: 'History settings' })
      expect(
        button.hasAttribute('disabled') || button.getAttribute('aria-disabled') === 'true',
      ).toBe(false)
    })
    await user.click(screen.getByRole('button', { name: 'History settings' }))
    const dialog = await screen.findByRole('dialog', { name: 'History settings' })
    expect(within(dialog).getByRole('radio', { name: '90 days (default)' })).toBeTruthy()
    expect(within(dialog).getByText('90 days is the longest your admin allows.')).toBeTruthy()
    expect(within(dialog).queryByRole('button', { name: /default/i })).toBeNull()
    await user.click(within(dialog).getByRole('button', { name: 'Clear history…' }))
    const confirm = await screen.findByRole('dialog', { name: 'Clear your history?' })
    await user.click(within(confirm).getByRole('button', { name: 'Clear history' }))
    expect(await screen.findByRole('heading', { name: 'History cleared' })).toBeTruthy()
    expect(
      requests.some((r) => r.method === 'DELETE' && r.path === '/api/me/recent-artifacts'),
    ).toBe(true)
    expect(screen.getByLabelText('History count').textContent).toBe('0')
  })

  it('saves the chosen preset', async () => {
    const bodies: unknown[] = []
    handlers.set('PUT /api/me/recent-artifacts/settings', async (req) => {
      const body = (await req.json()) as { retention_days: number | null }
      bodies.push(body)
      return json({
        effective_retention_days: body.retention_days ?? 90,
        server_retention_days: 90,
        user_retention_days: body.retention_days,
      })
    })
    const user = userEvent.setup()
    mount()
    await screen.findByRole('list', { name: 'Recently opened artifacts' })
    await waitFor(() =>
      expect(
        screen.getByRole('button', { name: 'History settings' }).hasAttribute('disabled'),
      ).toBe(false),
    )
    await user.click(screen.getByRole('button', { name: 'History settings' }))
    const dialog = await screen.findByRole('dialog', { name: 'History settings' })
    await user.click(within(dialog).getByRole('radio', { name: '30 days' }))
    await user.click(within(dialog).getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(bodies).toEqual([{ retention_days: 30 }]))
  })
})
