import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient, type ApiClient } from '../../api/client'
import {
  type BpMark,
  SourceCardPanel,
  SourceNoteMargin,
  placeMarks,
  sourceTitle,
  useBrainSentences,
  useSourceCard,
} from './SourceNotes'

const ART = 'art_1'
const SID = 'bs_0123456789abcdef'
const OTHER = 'bs_fedcba9876543210'

type Card = {
  sources: {
    who: string | null
    when: string | null
    their_words: string | null
    conversation_url: string | null
  }[]
  review_url: string | null
}

let card: Card
let status: number
let api: ApiClient

function json(body: unknown, code = 200) {
  return new Response(JSON.stringify(body), {
    status: code,
    headers: { 'Content-Type': 'application/json' },
  })
}

beforeEach(() => {
  status = 200
  card = {
    sources: [
      {
        who: 'Nils Eriksen',
        when: '2026-11-19T10:00:00Z',
        their_words: 'All MRR is already in EUR.',
        conversation_url: '/chat?session=s1',
      },
    ],
    review_url: null,
  }
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const req = new Request(input, init)
    const path = new URL(req.url).pathname
    if (req.method === 'GET' && path.startsWith(`/api/brain-pages/pages/${ART}/sentences/`))
      return status === 200 ? json(card) : json({ detail: 'Not Found' }, status)
    if (req.method === 'GET' && path === `/api/brain-pages/pages/${ART}/sentences`)
      return json({ sentences: [] })
    return json({ detail: `unhandled ${req.method} ${path}` }, 500)
  })
  api = createApiClient('csrf-test', 'http://localhost')
  vi.spyOn(api, 'GET')
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

function calls(): unknown[][] {
  return (api.GET as unknown as { mock: { calls: unknown[][] } }).mock.calls
}

function Card({ sid, revision }: { sid: string | null; revision: number | null }) {
  const query = useSourceCard(api, ART, sid, revision)
  return sid ? <SourceCardPanel query={query} /> : null
}

function Viewer({ marks }: { marks: BpMark[] }) {
  const [sid, setSid] = useState<string | null>(null)
  return (
    <>
      <SourceNoteMargin marks={marks} scrollY={0} onOpen={setSid} />
      <Card sid={sid} revision={3} />
    </>
  )
}

function mount(ui: React.ReactNode) {
  return render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      {ui}
    </QueryClientProvider>,
  )
}

describe('source notes', () => {
  it('opens the card for a dot', async () => {
    const user = userEvent.setup()
    mount(<Viewer marks={[{ sid: SID, top: 40 }]} />)
    await user.click(screen.getByRole('button', { name: 'Source of sentence 1' }))
    expect(api.GET).toHaveBeenCalledWith(
      '/api/brain-pages/pages/{artifact_id}/sentences/{sentence_id}',
      expect.objectContaining({
        params: expect.objectContaining({
          path: { artifact_id: ART, sentence_id: SID },
          query: { revision: 3 },
        }),
      }),
    )
    expect(await screen.findByText('Open conversation')).toBeVisible()
    expect(screen.getByText('Open conversation').closest('a')).toHaveAttribute(
      'href',
      '/chat?session=s1',
    )
    expect(screen.getByText('From memory · 1 source')).toBeInTheDocument()
    expect(screen.getByText('Nils Eriksen')).toBeInTheDocument()
    expect(screen.getByText(/All MRR is already in EUR\./)).toBeInTheDocument()
  })

  it('shows no Open conversation link without a url', async () => {
    card.sources[0]!.conversation_url = null
    mount(<Card sid={SID} revision={null} />)
    expect(await screen.findByText('Nils Eriksen')).toBeInTheDocument()
    expect(screen.queryByText('Open conversation')).not.toBeInTheDocument()
    expect(screen.queryByText('Review in Brain')).not.toBeInTheDocument()
  })

  it('asks for the head when no revision is given', async () => {
    mount(<Card sid={SID} revision={null} />)
    await screen.findByText('Nils Eriksen')
    const [, options] = calls()[0]!
    expect((options as { params: Record<string, unknown> }).params).not.toHaveProperty('query')
  })

  it('offers Review in Brain once for a curator', async () => {
    card.review_url = '/knowledge/memory?sel=mem_1'
    card.sources.push({
      who: null,
      when: null,
      their_words: 'Do not convert it again.',
      conversation_url: null,
    })
    mount(<Card sid={SID} revision={null} />)
    const review = await screen.findByText('Review in Brain')
    expect(review.closest('a')).toHaveAttribute('href', '/knowledge/memory?sel=mem_1')
    expect(screen.getByText('From memory · 2 sources')).toBeInTheDocument()
    expect(screen.getByText('Someone')).toBeInTheDocument()
    expect(screen.getAllByText('Open conversation')).toHaveLength(1)
  })

  it('shows who and when without a quote when the words are withheld', async () => {
    card.sources[0]!.their_words = null
    mount(<Card sid={SID} revision={null} />)
    expect(await screen.findByText('Nils Eriksen')).toBeInTheDocument()
    expect(screen.queryByText(/All MRR/)).not.toBeInTheDocument()
    expect(screen.queryByText(/“/)).not.toBeInTheDocument()
  })

  it('says so when no source is visible to the reader', async () => {
    card.sources = []
    mount(<Card sid={SID} revision={null} />)
    expect(await screen.findByText('No source you can see')).toBeInTheDocument()
  })

  it('treats a sentence the reader may not open like one with no source', async () => {
    status = 404
    mount(<Card sid={SID} revision={null} />)
    expect(await screen.findByText('No source you can see')).toBeInTheDocument()
  })

  it('offers Try again when the card fails to load', async () => {
    const user = userEvent.setup()
    status = 500
    mount(<Card sid={SID} revision={null} />)
    const retry = await screen.findByRole('button', { name: 'Try again' }, { timeout: 5000 })
    const before = calls().length
    status = 200
    await user.click(retry)
    expect(await screen.findByText('Nils Eriksen')).toBeInTheDocument()
    expect(calls().length).toBeGreaterThan(before)
  })

  it('draws one dot per sentence and marks the open one', () => {
    mount(
      <SourceNoteMargin
        marks={[
          { sid: SID, top: 40 },
          { sid: OTHER, top: 90 },
        ]}
        scrollY={0}
        active={OTHER}
        onOpen={() => {}}
      />,
    )
    const dots = screen.getAllByRole('button', { name: /^Source of sentence \d+$/ })
    expect(dots.map((dot) => dot.getAttribute('aria-label'))).toEqual([
      'Source of sentence 1',
      'Source of sentence 2',
    ])
    expect(dots[0]).toHaveAttribute('aria-pressed', 'false')
    expect(dots[1]).toHaveAttribute('aria-pressed', 'true')
  })

  it('keeps dots of one line apart when the text edge runs past the frame', () => {
    mount(
      <SourceNoteMargin
        marks={[
          { sid: SID, top: 40 },
          { sid: OTHER, top: 40 },
        ]}
        scrollY={0}
        edge={5000}
        onOpen={() => {}}
      />,
    )
    const lefts = screen
      .getAllByRole('button', { name: /^Source of sentence/ })
      .map((dot) => (dot.parentElement as HTMLElement).style.left)
    expect(new Set(lefts).size).toBe(2)
  })

  it('takes dots scrolled out of view out of the tab order', () => {
    mount(
      <SourceNoteMargin
        marks={[
          { sid: SID, top: 40 },
          { sid: OTHER, top: 400 },
          { sid: 'bs_1111111111111111', top: 900 },
        ]}
        scrollY={300}
        viewHeight={400}
        onOpen={() => {}}
      />,
    )
    const tab = screen
      .getAllByRole('button', { name: /^Source of sentence/ })
      .map((dot) => dot.getAttribute('tabindex'))
    expect(tab).toEqual(['-1', null, '-1'])
  })
})

describe('placeMarks', () => {
  it('moves the dots with the reading position', () => {
    expect(placeMarks([{ sid: SID, top: 140 }], 100)).toEqual([
      { sid: SID, number: 1, y: 40, column: 0, rowDots: 1 },
    ])
  })

  it('sets dots of sentences that start on one line side by side', () => {
    expect(
      placeMarks(
        [
          { sid: OTHER, top: 104 },
          { sid: SID, top: 100 },
          { sid: 'bs_1111111111111111', top: 140 },
        ],
        0,
      ).map((m) => m.column),
    ).toEqual([0, 1, 0])
  })

  it('numbers dots in page order and wraps a busy line after four dots', () => {
    const line = Array.from({ length: 5 }, (_, i) => ({
      sid: `bs_${String(i).repeat(16)}`,
      top: 100,
    }))
    expect(placeMarks(line, 0).map((m) => [m.number, m.column, m.y, m.rowDots])).toEqual([
      [1, 0, 100, 4],
      [2, 1, 100, 4],
      [3, 2, 100, 4],
      [4, 3, 100, 4],
      [5, 0, 118, 1],
    ])
  })

  it('keeps a lone dot beside the text when the frame is narrow', () => {
    mount(
      <SourceNoteMargin marks={[{ sid: SID, top: 40 }]} scrollY={0} edge={554} onOpen={() => {}} />,
    )
    const dot = screen.getByRole('button', { name: /^Source of sentence/ })
    expect((dot.parentElement as HTMLElement).style.left).toBe('min(558px, 100% - 24px)')
  })
})

describe('sourceTitle', () => {
  it('counts the sources', () => {
    expect(sourceTitle(1)).toBe('From memory · 1 source')
    expect(sourceTitle(3)).toBe('From memory · 3 sources')
  })
})

function Sentences({ head }: { head: number | null }) {
  const query = useBrainSentences(api, ART, null, head)
  return query.isSuccess ? <p>loaded {head}</p> : null
}

describe('useBrainSentences', () => {
  it('asks again for the new head after a republish', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const at = (head: number) => (
      <QueryClientProvider client={client}>
        <Sentences head={head} />
      </QueryClientProvider>
    )
    const view = render(at(4))
    await screen.findByText('loaded 4')
    view.rerender(at(5))
    await screen.findByText('loaded 5')
    const asked = calls()
      .filter(([path]) => path === '/api/brain-pages/pages/{artifact_id}/sentences')
      .map(([, options]) => (options as { params: { query?: unknown } }).params.query)
    expect(asked).toEqual([{ revision: 4 }, { revision: 5 }])
  })
})
