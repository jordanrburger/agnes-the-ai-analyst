import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { FileRef } from './sessionFiles'
import type { SidePane } from './useSidePane'
import { DeckPane } from './DeckPane'
import { SMALL_SCREEN_QUERY } from '../../deck-preview/DeckPreviewPane'
import type { DeckRef } from '../../deck-preview/events'
import { READY_REFRESH_MS } from '../../deck-preview/useDeck'
import { useDeckPane, type DeckPane as Pane } from './useDeckPane'

const KEY = 'a'.repeat(64)
const slide = (n: number) => ({ index: n, width: 1600, height: 900, image_url: `/img/${n}` })
const ready = {
  status: 'ready',
  path: 'outputs/q3.pptx',
  name: 'q3.pptx',
  key: KEY,
  slides: [slide(1), slide(2), slide(3)],
  slide_total: 3,
  truncated: false,
}
const rendering = {
  status: 'rendering',
  path: 'outputs/q3.pptx',
  name: 'q3.pptx',
  key: KEY,
  slides: [],
  slide_total: 0,
  truncated: false,
  retry_after_ms: 10,
}

const GONE = Symbol('404')
const BAD_GATEWAY = Symbol('502')

let responses: unknown[]
const calls: string[] = []
let pane: Pane
const sidePane: SidePane = {
  active: 'deck',
  isOpen: () => true,
  open: vi.fn(),
  close: vi.fn(),
  set: vi.fn(),
  closeAll: vi.fn(),
}

beforeEach(() => {
  responses = [ready]
  calls.length = 0
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(new Request(input, init).url)
    calls.push(url.pathname + url.search)
    const body = responses.length > 1 ? responses.shift() : responses[0]
    const status = body === GONE ? 404 : body === BAD_GATEWAY ? 502 : 200
    const failed = body === GONE || body === BAD_GATEWAY
    return new Response(JSON.stringify(failed ? { detail: 'failed' } : body), {
      status,
      headers: { 'Content-Type': 'application/json' },
    })
  })
})
afterEach(() => {
  vi.unstubAllGlobals()
})

const Harness = ({ chatId }: { chatId: string }) => {
  pane = useDeckPane(chatId, sidePane)
  return <DeckPane api={createApiClient('', 'http://localhost')} pane={pane} />
}

function renderPane() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const view = render(
    <QueryClientProvider client={client}>
      <Harness chatId="c1" />
    </QueryClientProvider>,
  )
  const switchChat = (chatId: string) =>
    view.rerender(
      <QueryClientProvider client={client}>
        <Harness chatId={chatId} />
      </QueryClientProvider>,
    )
  return { ...view, switchChat }
}

const Q3: FileRef = { path: 'outputs/q3.pptx', name: 'q3.pptx', size_bytes: 10 }

function open(
  file: FileRef = Q3,
  { decks = [], auto = false }: { decks?: DeckRef[]; auto?: boolean } = {},
) {
  act(() => pane.open(file, decks, auto))
}

const stubSmallScreen = () =>
  vi.stubGlobal('matchMedia', (q: string) => ({
    matches: q === SMALL_SCREEN_QUERY,
    addEventListener: () => {},
    removeEventListener: () => {},
  }))

const shown = () => document.querySelector('.deck-pane') !== null

describe('DeckPane', () => {
  it('stays hidden until opened, then shows slide 1 of 3 in the side pane', async () => {
    renderPane()
    expect(shown()).toBe(false)
    open()
    expect(await screen.findByRole('img', { name: 'Slide 1 of 3' })).toBeInTheDocument()
    expect(sidePane.open).toHaveBeenCalledWith('deck')
    expect(calls[0]).toBe('/api/chat/sessions/c1/files/deck?path=outputs%2Fq3.pptx')
  })

  it('polls while rendering, then shows the slides', async () => {
    responses = [rendering, ready]
    renderPane()
    open()
    expect(await screen.findByText('Rendering slides…')).toBeInTheDocument()
    expect(await screen.findByRole('img', { name: 'Slide 1 of 3' })).toBeInTheDocument()
    expect(calls[1]).toContain(`key=${KEY}`)
  })

  it('leaves Shift+arrows alone inside the pane', async () => {
    const user = userEvent.setup()
    renderPane()
    open()
    await screen.findByRole('img', { name: 'Slide 1 of 3' })
    screen.getByRole('heading', { name: 'q3.pptx' }).focus()
    await user.keyboard('{Shift>}{ArrowRight}{/Shift}')
    expect(screen.getByRole('img', { name: 'Slide 1 of 3' })).toBeInTheDocument()
  })

  it('pages with the buttons and the arrow keys', async () => {
    const user = userEvent.setup()
    renderPane()
    open()
    await screen.findByRole('img', { name: 'Slide 1 of 3' })
    await user.click(screen.getByRole('button', { name: 'Next slide' }))
    expect(screen.getByRole('img', { name: 'Slide 2 of 3' })).toBeInTheDocument()
    await user.keyboard('{ArrowRight}')
    expect(screen.getByRole('img', { name: 'Slide 3 of 3' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Next slide' })).toBeDisabled()
  })

  it('enlarges to cover the viewport, keeps paging, and steps back on Esc', async () => {
    const user = userEvent.setup()
    renderPane()
    open()
    await screen.findByRole('img', { name: 'Slide 1 of 3' })
    await user.click(screen.getByRole('button', { name: 'Enlarge deck preview' }))
    const dialog = screen.getByRole('dialog', { name: 'Deck preview' })
    expect(dialog).toHaveClass('deck-pane--expanded')
    expect(dialog).toHaveAttribute('aria-modal', 'true')
    await user.keyboard('{ArrowRight}')
    expect(screen.getByRole('img', { name: 'Slide 2 of 3' })).toBeInTheDocument()
    // The first Esc only shrinks the pane; the second one closes it.
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(shown()).toBe(true)
    expect(screen.getByRole('button', { name: 'Enlarge deck preview' })).toHaveFocus()
    await user.keyboard('{Escape}')
    expect(shown()).toBe(false)
  })

  it('keeps focus inside the pane enlarged by a click on the slide', async () => {
    const user = userEvent.setup()
    renderPane()
    open()
    await user.click(await screen.findByRole('img', { name: 'Slide 1 of 3' }))
    const dialog = screen.getByRole('dialog', { name: 'Deck preview' })
    const focusable = [...dialog.querySelectorAll<HTMLElement>('a[href], button:not(:disabled)')]
    const first = focusable[0]!
    const last = focusable[focusable.length - 1]!
    last.focus()
    await user.tab()
    expect(first).toHaveFocus()
    await user.tab({ shift: true })
    expect(last).toHaveFocus()
    // Enlarged, a click on the slide is not a toggle (reading is), and ×
    // steps back to the side pane like Esc rather than closing it all.
    await user.click(screen.getByRole('img', { name: 'Slide 1 of 3' }))
    expect(screen.getByRole('dialog')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Close enlarged view' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(shown()).toBe(true)
  })

  it('pages with the arrow keys after a click outside the pane, but not while typing', async () => {
    const user = userEvent.setup()
    const composer = document.createElement('textarea')
    const outside = document.createElement('p')
    outside.textContent = 'an answer'
    document.body.append(composer, outside)
    renderPane()
    open()
    await screen.findByRole('img', { name: 'Slide 1 of 3' })
    await user.click(composer)
    await user.keyboard('{ArrowRight}')
    expect(screen.getByRole('img', { name: 'Slide 1 of 3' })).toBeInTheDocument()
    await user.click(outside)
    await user.keyboard('{ArrowRight}')
    expect(screen.getByRole('img', { name: 'Slide 2 of 3' })).toBeInTheDocument()
    composer.remove()
    outside.remove()
  })

  it('offers no enlarging while there are no slides to show', async () => {
    responses = [rendering]
    renderPane()
    open()
    await screen.findByText('Rendering slides…')
    expect(screen.queryByRole('button', { name: 'Enlarge deck preview' })).not.toBeInTheDocument()
  })

  it('offers Download, Try again and the text preview when the host failed', async () => {
    const failed = {
      ...ready,
      status: 'failed',
      slides: [],
      reason: 'Rendering the slides took too long.',
      can_retry: true,
      text_preview: true,
    }
    responses = [failed, failed, ready]
    const openFilePreview = vi.fn()
    const onFilePreview = (e: Event) => openFilePreview((e as CustomEvent).detail)
    document.addEventListener('agnes:file-preview-open', onFilePreview)
    const user = userEvent.setup()
    renderPane()
    open()
    expect(await screen.findByText(/Rendering the slides took too long\./)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Download' })).toHaveAttribute(
      'href',
      '/api/chat/sessions/c1/files/download?path=outputs%2Fq3.pptx',
    )
    await user.click(screen.getByRole('button', { name: 'Try again' }))
    await waitFor(() => expect(calls.some((c) => c.includes('retry=true'))).toBe(true))
    await user.click(screen.getByRole('button', { name: 'Show slide text' }))
    expect(openFilePreview).toHaveBeenCalledWith(
      expect.objectContaining({
        previewUrl: '/api/chat/sessions/c1/files/preview?path=outputs%2Fq3.pptx',
        filename: 'q3.pptx',
      }),
    )
    document.removeEventListener('agnes:file-preview-open', onFilePreview)
  })

  it('closes on Close and gives the side pane back', async () => {
    const user = userEvent.setup()
    renderPane()
    open()
    await user.click(await screen.findByRole('button', { name: 'Close deck preview' }))
    expect(shown()).toBe(false)
    expect(sidePane.close).toHaveBeenCalledWith('deck')
  })

  it('offers only Download for a damaged file', async () => {
    responses = [{ ...ready, status: 'failed', slides: [], reason: 'It may be damaged.' }]
    renderPane()
    open()
    expect(await screen.findByText("Couldn't show the slides")).toBeInTheDocument()
    expect(screen.getAllByRole('link', { name: 'Download' })).toHaveLength(1)
    expect(screen.queryByRole('button', { name: 'Try again' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Show slide text' })).not.toBeInTheDocument()
  })

  it('keeps a closed deck closed on its next automatic open, but not another deck', async () => {
    const user = userEvent.setup()
    renderPane()
    open(Q3)
    await user.click(await screen.findByRole('button', { name: 'Close deck preview' }))
    open(Q3, { auto: true })
    expect(shown()).toBe(false)
    open({ ...Q3, size_bytes: 20 }, { auto: true })
    await waitFor(() => expect(shown()).toBe(true))
    await user.click(await screen.findByRole('button', { name: 'Close deck preview' }))
    open({ path: 'outputs/q4.pptx', name: 'q4.pptx', size_bytes: 10 }, { auto: true })
    await waitFor(() => expect(shown()).toBe(true))
  })

  it('does not open by itself on a small screen', async () => {
    stubSmallScreen()
    renderPane()
    open(Q3, { auto: true })
    expect(shown()).toBe(false)
    open()
    await waitFor(() => expect(shown()).toBe(true))
  })

  it('counts against the whole deck and says how many slides are not previewed', async () => {
    responses = [{ ...ready, slide_total: 5, truncated: true }]
    renderPane()
    open()
    expect(await screen.findByRole('img', { name: 'Slide 1 of 5' })).toBeInTheDocument()
    expect(screen.getByText(/slides 4–5 aren't previewed/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /\+2 more/ })).toBeInTheDocument()
  })

  it('switches between the decks of the chat', async () => {
    const user = userEvent.setup()
    const decks = [
      { path: 'outputs/q3.pptx', name: 'q3.pptx' },
      { path: 'outputs/q4.pptx', name: 'q4.pptx' },
    ]
    renderPane()
    open(Q3, { decks })
    await screen.findByRole('img', { name: 'Slide 1 of 3' })
    await user.selectOptions(
      screen.getByRole('combobox', { name: /Deck, 2 in this chat/ }),
      'outputs/q4.pptx',
    )
    await waitFor(() =>
      expect(calls.at(-1)).toBe('/api/chat/sessions/c1/files/deck?path=outputs%2Fq4.pptx'),
    )
  })

  it('keeps focus on the switcher and the enlarged view while switching decks', async () => {
    const user = userEvent.setup()
    const decks = [
      { path: 'outputs/q3.pptx', name: 'q3.pptx' },
      { path: 'outputs/q4.pptx', name: 'q4.pptx' },
    ]
    renderPane()
    open(Q3, { decks })
    await user.click(await screen.findByRole('button', { name: 'Enlarge deck preview' }))
    const select = screen.getByRole('combobox', { name: /Deck, 2 in this chat/ })
    await user.selectOptions(select, 'outputs/q4.pptx')
    await waitFor(() => expect(calls.at(-1)).toContain('q4.pptx'))
    expect(screen.getByRole('dialog', { name: 'Deck preview' })).toBeInTheDocument()
    expect(screen.getByRole('combobox', { name: /Deck, 2 in this chat/ })).toHaveFocus()
  })

  it('remembers the version of a deck closed after a switch', async () => {
    const user = userEvent.setup()
    const decks = [
      { path: 'outputs/q3.pptx', name: 'q3.pptx', version: 'size:10' },
      { path: 'outputs/q4.pptx', name: 'q4.pptx', version: 'size:30' },
    ]
    renderPane()
    open(Q3, { decks })
    await user.selectOptions(
      await screen.findByRole('combobox', { name: /Deck, 2 in this chat/ }),
      'outputs/q4.pptx',
    )
    await user.click(screen.getByRole('button', { name: 'Close deck preview' }))
    open({ path: 'outputs/q4.pptx', name: 'q4.pptx', size_bytes: 30 }, { auto: true })
    expect(shown()).toBe(false)
  })

  it('asks the server to retry only on the first fetch after Try again', async () => {
    const failed = { ...ready, status: 'failed', slides: [], can_retry: true }
    responses = [failed, { ...rendering }, { ...rendering }, ready]
    const user = userEvent.setup()
    renderPane()
    open()
    await user.click(await screen.findByRole('button', { name: 'Try again' }))
    await screen.findByRole('img', { name: 'Slide 1 of 3' })
    expect(calls.filter((c) => c.includes('retry=true'))).toHaveLength(1)
  })

  it('leaves the arrow keys to an open menu and to a table scrolled sideways', async () => {
    const user = userEvent.setup()
    const menu = document.createElement('div')
    menu.setAttribute('role', 'menu')
    document.body.appendChild(menu)
    renderPane()
    open()
    await screen.findByRole('img', { name: 'Slide 1 of 3' })
    // jsdom has no layout: a menu with a box is an open one.
    menu.getClientRects = () => [new DOMRect(0, 0, 10, 10)] as unknown as DOMRectList
    await user.click(document.body)
    await user.keyboard('{ArrowRight}')
    expect(screen.getByRole('img', { name: 'Slide 1 of 3' })).toBeInTheDocument()
    menu.remove()

    const table = document.createElement('div')
    table.style.overflowX = 'auto'
    Object.defineProperty(table, 'scrollWidth', { value: 900 })
    Object.defineProperty(table, 'clientWidth', { value: 300 })
    const cell = document.createElement('span')
    cell.textContent = 'wide'
    table.appendChild(cell)
    document.body.appendChild(table)
    await user.click(cell)
    await user.keyboard('{ArrowRight}')
    expect(screen.getByRole('img', { name: 'Slide 1 of 3' })).toBeInTheDocument()
    table.remove()
  })

  it('steps back on Esc from the page, but leaves a focused control its Esc', async () => {
    const user = userEvent.setup()
    const control = document.createElement('button')
    control.textContent = 'a page control'
    document.body.appendChild(control)
    renderPane()
    open()
    await screen.findByRole('img', { name: 'Slide 1 of 3' })
    await user.click(screen.getByRole('button', { name: 'Enlarge deck preview' }))
    await user.click(document.body)
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(shown()).toBe(true)
    control.focus()
    await user.keyboard('{Escape}')
    expect(shown()).toBe(true)
    await user.click(document.body)
    await user.keyboard('{Escape}')
    expect(shown()).toBe(false)
    control.remove()
  })

  it('does not enlarge on a small screen, where the sheet is already full screen', async () => {
    stubSmallScreen()
    const user = userEvent.setup()
    renderPane()
    open()
    await user.click(await screen.findByRole('img', { name: 'Slide 1 of 3' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('offers no download for a deck that is gone', async () => {
    responses = [GONE]
    renderPane()
    open()
    expect(await screen.findByText('This deck is no longer in the chat')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Download' })).not.toBeInTheDocument()
  })

  it('closes when a different chat opens', async () => {
    const view = renderPane()
    open()
    await screen.findByRole('img', { name: 'Slide 1 of 3' })
    view.switchChat('c2')
    await waitFor(() => expect(shown()).toBe(false))
  })

  it('re-reads the file when the same deck is opened again', async () => {
    renderPane()
    open()
    await screen.findByRole('img', { name: 'Slide 1 of 3' })
    act(() => pane.close())
    await waitFor(() => expect(shown()).toBe(false))
    open()
    await waitFor(() => expect(calls).toHaveLength(2))
    expect(calls[1]).toBe('/api/chat/sessions/c1/files/deck?path=outputs%2Fq3.pptx')
  })

  it('re-fetches a ready deck while open, renewing its slide URLs', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      renderPane()
      open()
      await screen.findByRole('img', { name: 'Slide 1 of 3' })
      expect(calls).toHaveLength(1)
      await act(() => vi.advanceTimersByTimeAsync(READY_REFRESH_MS))
      await waitFor(() => expect(calls).toHaveLength(2))
    } finally {
      vi.useRealTimers()
    }
  })

  it('keeps the slides through a transient refetch failure', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      responses = [ready, BAD_GATEWAY]
      renderPane()
      open()
      await screen.findByRole('img', { name: 'Slide 1 of 3' })
      await act(() => vi.advanceTimersByTimeAsync(READY_REFRESH_MS))
      await waitFor(() => expect(calls).toHaveLength(2))
      await act(() => vi.advanceTimersByTimeAsync(50))
      expect(screen.getByRole('img', { name: 'Slide 1 of 3' })).toBeTruthy()
      expect(screen.queryByRole('alert')).toBeNull()
    } finally {
      vi.useRealTimers()
    }
  })

  it('drops the slides when a refetch finds the deck gone', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      responses = [ready, GONE]
      renderPane()
      open()
      await screen.findByRole('img', { name: 'Slide 1 of 3' })
      await act(() => vi.advanceTimersByTimeAsync(READY_REFRESH_MS))
      await screen.findByText('This deck is no longer in the chat')
      expect(screen.queryByRole('img', { name: /Slide/ })).toBeNull()
    } finally {
      vi.useRealTimers()
    }
  })

  it('leaves focus in the composer on an automatic open', async () => {
    const composer = document.createElement('textarea')
    document.body.appendChild(composer)
    try {
      renderPane()
      composer.focus()
      open(Q3, { auto: true })
      await screen.findByRole('img', { name: 'Slide 1 of 3' })
      expect(composer).toHaveFocus()
    } finally {
      composer.remove()
    }
  })

  it('re-fetches without the key when a slide image is gone, keeping the place', async () => {
    const user = userEvent.setup()
    renderPane()
    open()
    await screen.findByRole('img', { name: 'Slide 1 of 3' })
    await user.click(screen.getByRole('button', { name: 'Next slide' }))
    fireEvent.error(screen.getByRole('img', { name: 'Slide 2 of 3' }))
    await waitFor(() => expect(calls).toHaveLength(2))
    expect(calls[1]).toBe('/api/chat/sessions/c1/files/deck?path=outputs%2Fq3.pptx')
    expect(await screen.findByRole('img', { name: 'Slide 2 of 3' })).toBeInTheDocument()
    // Throttled: a second failure right away does not fetch again.
    fireEvent.error(screen.getByRole('img', { name: 'Slide 2 of 3' }))
    await act(() => new Promise((r) => setTimeout(r, 20)))
    expect(calls).toHaveLength(2)
  })

  it('starts another file on slide 1 even when its bytes match the open deck', async () => {
    const user = userEvent.setup()
    renderPane()
    open()
    await screen.findByRole('img', { name: 'Slide 1 of 3' })
    await user.click(screen.getByRole('button', { name: 'Next slide' }))
    expect(screen.getByRole('img', { name: 'Slide 2 of 3' })).toBeInTheDocument()
    // The mock serves the same key for every path: a byte-identical copy.
    open({ path: 'outputs/copy.pptx', name: 'copy.pptx', size_bytes: 10 })
    await waitFor(() => expect(calls.at(-1)).toContain('copy.pptx'))
    expect(await screen.findByRole('img', { name: 'Slide 1 of 3' })).toBeInTheDocument()
  })
})
