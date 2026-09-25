import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { DeckPreviewIsland } from './DeckPreviewIsland'
import { OPEN } from './events'
import { READY_REFRESH_MS } from './useDeck'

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

// Same idiom as the pilot's KnowledgeDigestsPage.test.tsx: a queue of bodies,
// and every request's path + query recorded.
let responses: unknown[]
const calls: string[] = []
let shell: HTMLElement
let mount: HTMLElement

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
  shell = document.createElement('div')
  shell.className = 'cloud-chat-shell'
  mount = document.createElement('div')
  mount.dataset.agnesIsland = 'deck-preview'
  mount.hidden = true
  shell.appendChild(mount)
  document.body.appendChild(shell)
})
afterEach(() => {
  vi.unstubAllGlobals()
  shell.remove()
})

function renderIsland() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  // Node's Request rejects relative URLs, hence the absolute base in tests only.
  const api = createApiClient('', 'http://localhost')
  return render(
    <QueryClientProvider client={client}>
      <DeckPreviewIsland mount={mount} api={api} />
    </QueryClientProvider>,
    { container: mount },
  )
}
function open(
  detail: Record<string, unknown> = { chatId: 'c1', path: 'outputs/q3.pptx', name: 'q3.pptx' },
) {
  act(() => {
    document.dispatchEvent(new CustomEvent(OPEN, { detail }))
  })
}

describe('DeckPreviewIsland', () => {
  it('stays hidden until opened, then shows slide 1 of 3 and marks the shell', async () => {
    renderIsland()
    expect(mount.hidden).toBe(true)
    open()
    expect(await screen.findByRole('img', { name: 'Slide 1 of 3' })).toBeInTheDocument()
    expect(mount.hidden).toBe(false)
    expect(shell.classList.contains('has-preview-pane')).toBe(true)
    expect(calls[0]).toBe('/api/chat/sessions/c1/files/deck?path=outputs%2Fq3.pptx')
  })

  it('polls while rendering, then shows the slides', async () => {
    responses = [rendering, ready]
    renderIsland()
    open()
    expect(await screen.findByText('Rendering slides…')).toBeInTheDocument()
    expect(await screen.findByRole('img', { name: 'Slide 1 of 3' })).toBeInTheDocument()
    expect(calls[1]).toContain(`key=${KEY}`)
  })

  it('pages with the buttons and the arrow keys', async () => {
    const user = userEvent.setup()
    renderIsland()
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
    renderIsland()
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
    expect(mount.hidden).toBe(false)
    expect(screen.getByRole('button', { name: 'Enlarge deck preview' })).toHaveFocus()
    await user.keyboard('{Escape}')
    expect(mount.hidden).toBe(true)
  })

  it('keeps focus inside the enlarged pane and toggles on a double click', async () => {
    const user = userEvent.setup()
    renderIsland()
    open()
    await user.dblClick(await screen.findByRole('img', { name: 'Slide 1 of 3' }))
    const dialog = screen.getByRole('dialog', { name: 'Deck preview' })
    const focusable = [...dialog.querySelectorAll<HTMLElement>('a[href], button:not(:disabled)')]
    const first = focusable[0]!
    const last = focusable[focusable.length - 1]!
    last.focus()
    await user.tab()
    expect(first).toHaveFocus()
    await user.tab({ shift: true })
    expect(last).toHaveFocus()
    await user.dblClick(screen.getByRole('img', { name: 'Slide 1 of 3' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('offers no enlarging while there are no slides to show', async () => {
    responses = [rendering]
    renderIsland()
    open()
    await screen.findByText('Rendering slides…')
    expect(screen.queryByRole('button', { name: 'Enlarge deck preview' })).not.toBeInTheDocument()
  })

  it('offers the text preview when the render failed', async () => {
    responses = [
      { ...ready, status: 'failed', slides: [], reason: 'The deck took too long to render.' },
    ]
    const openFilePreview = vi.fn()
    vi.stubGlobal('openFilePreview', openFilePreview)
    const user = userEvent.setup()
    renderIsland()
    open()
    expect(await screen.findByText('The deck took too long to render.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Show slide text' }))
    expect(openFilePreview).toHaveBeenCalledWith(
      expect.objectContaining({
        previewUrl: '/api/chat/sessions/c1/files/preview?path=outputs%2Fq3.pptx',
        filename: 'q3.pptx',
      }),
    )
  })

  it('closes on another side-panel tenant and on Close, and clears the shell class', async () => {
    const user = userEvent.setup()
    renderIsland()
    open()
    await screen.findByRole('img', { name: 'Slide 1 of 3' })
    act(() => {
      document.dispatchEvent(new CustomEvent('chat:side-panel-open', { detail: 'files' }))
    })
    await waitFor(() => expect(mount.hidden).toBe(true))
    expect(shell.classList.contains('has-preview-pane')).toBe(false)
    open()
    await user.click(await screen.findByRole('button', { name: 'Close deck preview' }))
    expect(mount.hidden).toBe(true)
  })

  it('ignores an automatic open after the user closed the pane in that chat', async () => {
    const user = userEvent.setup()
    renderIsland()
    open()
    await user.click(await screen.findByRole('button', { name: 'Close deck preview' }))
    open({ chatId: 'c1', path: 'outputs/q4.pptx', name: 'q4.pptx', auto: true })
    expect(mount.hidden).toBe(true)
    open({ chatId: 'c1', path: 'outputs/q4.pptx', name: 'q4.pptx' })
    await waitFor(() => expect(mount.hidden).toBe(false))
  })

  it('closes when a different chat opens', async () => {
    renderIsland()
    open()
    await screen.findByRole('img', { name: 'Slide 1 of 3' })
    act(() => {
      document.dispatchEvent(new CustomEvent('agnes:session-open', { detail: { chatId: 'c2' } }))
    })
    await waitFor(() => expect(mount.hidden).toBe(true))
  })

  it('re-reads the file when the same deck is opened again', async () => {
    renderIsland()
    open()
    await screen.findByRole('img', { name: 'Slide 1 of 3' })
    act(() => {
      document.dispatchEvent(new CustomEvent('agnes:deck-preview-close'))
    })
    await waitFor(() => expect(mount.hidden).toBe(true))
    open()
    await waitFor(() => expect(calls).toHaveLength(2))
    expect(calls[1]).toBe('/api/chat/sessions/c1/files/deck?path=outputs%2Fq3.pptx')
  })

  it('marks itself ready only while its listeners are installed', () => {
    const view = renderIsland()
    expect(mount.dataset.ready).toBe('1')
    view.unmount()
    expect(mount.dataset.ready).toBeUndefined()
  })

  it('re-fetches a ready deck while open, renewing its slide URLs', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      renderIsland()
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
      renderIsland()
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
      renderIsland()
      open()
      await screen.findByRole('img', { name: 'Slide 1 of 3' })
      await act(() => vi.advanceTimersByTimeAsync(READY_REFRESH_MS))
      await screen.findByText('This file is no longer in the session.')
      expect(screen.queryByRole('img', { name: /Slide/ })).toBeNull()
    } finally {
      vi.useRealTimers()
    }
  })

  it('leaves focus in the composer on an automatic open', async () => {
    const composer = document.createElement('textarea')
    document.body.appendChild(composer)
    try {
      renderIsland()
      composer.focus()
      open({ chatId: 'c1', path: 'outputs/q3.pptx', name: 'q3.pptx', auto: true })
      await screen.findByRole('img', { name: 'Slide 1 of 3' })
      expect(composer).toHaveFocus()
    } finally {
      composer.remove()
    }
  })

  it('re-fetches without the key when a slide image is gone, keeping the place', async () => {
    const user = userEvent.setup()
    renderIsland()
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
    renderIsland()
    open()
    await screen.findByRole('img', { name: 'Slide 1 of 3' })
    await user.click(screen.getByRole('button', { name: 'Next slide' }))
    expect(screen.getByRole('img', { name: 'Slide 2 of 3' })).toBeInTheDocument()
    // The mock serves the same key for every path: a byte-identical copy.
    open({ chatId: 'c1', path: 'outputs/copy.pptx', name: 'copy.pptx' })
    await waitFor(() => expect(calls.at(-1)).toContain('copy.pptx'))
    expect(await screen.findByRole('img', { name: 'Slide 1 of 3' })).toBeInTheDocument()
  })
})
