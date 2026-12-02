import { QueryClient, QueryClientProvider, useQuery } from '@tanstack/react-query'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { artifactDetailApi, KEYS } from './api'
import { isNearbyOff } from '../nearby/nearby'
import { NearbySection } from './NearbySection'

type Handler = (req: Request) => Response | Promise<Response>
const handlers = new Map<string, Handler>()

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const OK = { status: 'ok', reason: null, partial: false }

function result(overrides: Record<string, unknown> = {}) {
  return {
    artifact_id: 'b2',
    title: 'Warehouse postmortem',
    page_id: null,
    page_title: null,
    score: 0.618,
    matched: 2,
    already_linked: false,
    pairs: [
      {
        source_heading: 'Plan > Root cause',
        heading: 'Postmortem > Downstream write pressure',
        snippet: 'The backfill saturated the warehouse.',
        page_id: 'pg_1',
        open: {
          artifact_id: 'b2',
          page_id: 'pg_1',
          section_id: 's1',
          tool: 'artifact_page_section_read',
        },
      },
    ],
    ...overrides,
  }
}

function nearbyBody(data: unknown[], index: Record<string, unknown> = OK) {
  return {
    level: 'artifact',
    source: { artifact_id: 'a1' },
    index,
    data,
    has_more: false,
  }
}

beforeEach(() => {
  handlers.clear()
  handlers.set('GET /api/artifacts', () =>
    json({
      data: [{ id: 'b2', url: 'https://reader.example/p/sh1' }],
      limit: 1,
      offset: 0,
      total: 1,
    }),
  )
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const handler = handlers.get(`${req.method} ${new URL(req.url).pathname}`)
    if (!handler) return json({ detail: `unhandled ${req.method} ${req.url}` }, 500)
    return handler(req)
  })
})
afterEach(() => {
  vi.unstubAllGlobals()
})

function Harness({ canEdit }: { canEdit: boolean }) {
  const client = artifactDetailApi(createApiClient('csrf-test', 'http://localhost'))
  const query = useQuery({
    queryKey: KEYS.nearby('a1'),
    queryFn: () => client.nearby('a1', 5),
    retry: false,
  })
  if (isNearbyOff(query.error)) return <p>hidden</p>
  return (
    <NearbySection
      client={client}
      artifactId="a1"
      query={query}
      active
      canEdit={canEdit}
      pageLinks
    />
  )
}

function mount(canEdit = true) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={queryClient}>
      <Harness canEdit={canEdit} />
    </QueryClientProvider>,
  )
}

describe('NearbySection', () => {
  it('shows a result with its coverage, the matched Page and Add to related', async () => {
    let linked = ''
    handlers.set('GET /api/artifacts/a1/nearby', () => json(nearbyBody([result()])))
    handlers.set('POST /api/artifacts/a1/related', async (req) => {
      linked = ((await req.json()) as { target: string }).target
      return json({ id: 'b2' })
    })
    mount()
    expect(
      await screen.findByText(
        'Covers 62% · Strongest match: “Root cause” and “Downstream write pressure”',
      ),
    ).toBeTruthy()
    await waitFor(() =>
      expect(
        screen
          .getByRole('link', { name: 'Warehouse postmortem, opens in a new tab' })
          .getAttribute('href'),
      ).toBe('https://reader.example/p/sh1/pages/pg_1'),
    )
    await userEvent.click(screen.getByRole('button', { name: 'Add to related' }))
    await waitFor(() => expect(linked).toBe('b2'))
  })

  it('uses the explanation when the server sends one and marks linked results', async () => {
    handlers.set('GET /api/artifacts/a1/nearby', () =>
      json(
        nearbyBody([
          result({
            already_linked: true,
            explanation: {
              coverage_pct: 71,
              top_pair: { source_heading: 'Risks', heading: 'Capacity' },
              shared_terms: ['backfill'],
              sentence: 'Covers 71% of this document.',
            },
          }),
        ]),
      ),
    )
    mount()
    expect(await screen.findByText('Covers 71%')).toBeTruthy()
    expect(screen.getByText('Related')).toBeTruthy()
    expect(
      screen.getByText('Strongest match: “Risks” and “Capacity” · Shared terms: backfill'),
    ).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Add to related' })).toBeNull()
  })

  it('shows an identical heading once in the strongest match', async () => {
    handlers.set('GET /api/artifacts/a1/nearby', () =>
      json(
        nearbyBody([
          result({
            explanation: {
              coverage_pct: 50,
              top_pair: { source_heading: 'External Message', heading: ' external message ' },
              shared_terms: [],
              sentence: 'Covers 50% of this document.',
            },
          }),
        ]),
      ),
    )
    mount(false)
    expect(await screen.findByText('Covers 50%')).toBeTruthy()
    expect(screen.getByText('Strongest match: “external message”')).toBeTruthy()
  })

  it('names no strongest match when the top pair has no headings', async () => {
    handlers.set('GET /api/artifacts/a1/nearby', () =>
      json(
        nearbyBody([
          result({
            explanation: {
              coverage_pct: 40,
              top_pair: { source_heading: '', heading: ' ' },
              shared_terms: [],
              sentence: 'Covers 40% of this document.',
            },
          }),
        ]),
      ),
    )
    mount(false)
    expect(await screen.findByText('Covers 40%')).toBeTruthy()
    expect(screen.queryByText(/Strongest match/)).toBeNull()
  })

  it('says why when the index is not ready or nothing is close', async () => {
    handlers.set('GET /api/artifacts/a1/nearby', () =>
      json(nearbyBody([], { status: 'pending', reason: 'Not indexed yet.', partial: false })),
    )
    const first = mount()
    expect(await screen.findByText('Not indexed yet.')).toBeTruthy()
    first.unmount()
    handlers.set('GET /api/artifacts/a1/nearby', () => json(nearbyBody([])))
    mount()
    expect(await screen.findByText('Nothing close enough to show.')).toBeTruthy()
  })

  it('is hidden while better search is off', async () => {
    handlers.set('GET /api/artifacts/a1/nearby', () =>
      json({ detail: { error: 'better_search_disabled', message: 'off' } }, 404),
    )
    mount()
    expect(await screen.findByText('hidden')).toBeTruthy()
  })
})
