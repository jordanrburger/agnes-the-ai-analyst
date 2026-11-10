import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { parseEmbedRequest, playerSrc } from './embedRequest'

const ROOT = join(__dirname, '..', '..', '..', '..')
const read = (path: string) => readFileSync(join(ROOT, path), 'utf8')
const HELPER = read('app/web/static/artifacts/embeds.js')
const REVIEW_HELPER = read('app/web/static/artifacts/review-embed.js')

interface Vector {
  name: string
  input: string
  expect: {
    provider: string
    fields: Record<string, string>
    url: string
    query?: string
  } | null
}

const VECTORS = JSON.parse(read('tests/fixtures/artifact_embed_vectors.json')) as Vector[]

interface HelperApi {
  parse: (url: unknown) => { provider: string; fields: Record<string, string> } | null
  playerQuery: (ref: unknown) => string
  targetUrl: (ref: unknown) => string
  PROVIDERS: Record<string, { inline: boolean }>
}

interface FakeWindow {
  parent: { postMessage: ReturnType<typeof vi.fn> }
  open: ReturnType<typeof vi.fn>
  matchMedia: (query: string) => { matches: boolean }
  innerWidth: number
  addEventListener: (type: string, handler: () => void) => void
  loadHandlers: Array<() => void>
}

const YT = 'dQw4w9WgXcQ'
const SHEET = '1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgvE2upms'
const PLAYER = 'https://hub.example.com/_embed/play'

const fakeWindow = (over: Partial<FakeWindow> = {}): FakeWindow => {
  const loadHandlers: Array<() => void> = []
  return {
    parent: { postMessage: vi.fn() },
    open: vi.fn(),
    matchMedia: () => ({ matches: true }),
    innerWidth: 1280,
    addEventListener: (type, handler) => {
      if (type === 'load') loadHandlers.push(handler)
    },
    loadHandlers,
    ...over,
  }
}

const load = (
  attrs: Record<string, string>,
  win: FakeWindow = fakeWindow(),
  source: string = HELPER,
) => {
  const script = document.createElement('script')
  script.setAttribute('src', '/_static/embeds.js')
  script.setAttribute('data-mode', attrs.mode ?? 'top')
  script.setAttribute('data-google', attrs.google ?? 'on')
  script.setAttribute('data-google-off', attrs.googleOff ?? 'live-data')
  script.setAttribute('data-parent-origin', attrs.parent ?? '')
  script.setAttribute('data-player', attrs.player ?? PLAYER)
  document.head.appendChild(script)
  const mod: { exports: HelperApi } = { exports: {} as HelperApi }
  new Function('module', 'document', 'window', source)(mod, document, win)
  return { win, api: mod.exports }
}

const page = (html: string) => {
  document.body.innerHTML = html
}

const link = (href: string, text = 'My video') =>
  `<p><a href="${href}" data-agnes-embed>${text}</a></p>`

const click = (node: Element, init: MouseEventInit = {}) => {
  const event = new MouseEvent('click', { bubbles: true, cancelable: true, button: 0, ...init })
  node.dispatchEvent(event)
  return event
}

afterEach(() => {
  document.body.innerHTML = ''
  document.head.innerHTML = ''
})

describe('shared parser vectors', () => {
  const { api } = load({ mode: 'inert' })
  it.each(VECTORS.map((v) => [v.name, v] as const))('%s', (_name, vector) => {
    const ref = api.parse(vector.input)
    if (vector.expect === null) {
      expect(ref).toBeNull()
      return
    }
    expect(ref).not.toBeNull()
    expect(ref?.provider).toBe(vector.expect.provider)
    expect(ref?.fields).toEqual(vector.expect.fields)
    expect(api.targetUrl(ref)).toBe(vector.expect.url)
    if (vector.expect.query !== undefined) expect(api.playerQuery(ref)).toBe(vector.expect.query)
  })
})

describe('cards on a top-level page', () => {
  it('renders a card named by the registry, with the author title as text only', () => {
    page(link(`https://vimeo.com/76979871`, 'Totally &lt;img src=x onerror=alert(1)&gt; YouTube'))
    load({})
    const card = document.querySelector('.agnes-embed-card') as HTMLElement
    expect(card.querySelector('.agnes-embed-provider')?.textContent).toBe('Vimeo')
    expect(card.querySelector('.agnes-embed-title')?.textContent).toContain('Totally <img')
    expect(card.querySelector('img')).toBeNull()
    const open = card.querySelector('button.agnes-embed-open')
    expect(open).not.toBeNull()
    expect(open?.getAttribute('aria-label')).toBe(
      'Play Totally <img src=x onerror=alert(1)> YouTube (Vimeo), opens in a new window',
    )
    expect(card.getAttribute('role')).toBeNull()
    expect(card.querySelector('button a')).toBeNull()
  })

  it('keeps the author link inside the card and adds a visible player link', () => {
    page(link(`https://www.youtube.com/watch?v=${YT}`))
    load({})
    const links = [...document.querySelectorAll('.agnes-embed-card a')] as HTMLAnchorElement[]
    const original = links.find((a) => a.hasAttribute('data-agnes-embed'))
    const fallback = links.find((a) => !a.hasAttribute('data-agnes-embed'))
    expect(original?.getAttribute('href')).toBe(`https://www.youtube.com/watch?v=${YT}`)
    expect(original?.textContent).toBe('Open on YouTube ↗ (opens in a new tab)')
    expect(original?.getAttribute('target')).toBe('_blank')
    expect(fallback?.getAttribute('href')).toBe(`${PLAYER}?p=youtube&id=${YT}`)
    expect(fallback?.getAttribute('target')).toBe('_blank')
    expect(fallback?.getAttribute('rel')).toBe('noopener noreferrer')
    expect(fallback?.textContent).toBe('Open player ↗ (opens in a new tab)')
  })

  it('truncates a long title to 200 characters', () => {
    page(link(`https://youtu.be/${YT}`, 'x'.repeat(500)))
    load({})
    expect(document.querySelector('.agnes-embed-title')?.textContent?.length).toBe(200)
  })

  it('opens a popup window on a fine pointer and a wide screen, synchronously in the click', () => {
    page(link(`https://youtu.be/${YT}`))
    const { win } = load({})
    const event = click(document.querySelector('.agnes-embed-open') as Element)
    expect(event.defaultPrevented).toBe(true)
    expect(win.open).toHaveBeenCalledTimes(1)
    expect(win.open).toHaveBeenCalledWith(
      `${PLAYER}?p=youtube&id=${YT}`,
      '_blank',
      'popup,width=960,height=600,noopener',
    )
  })

  it('opens a plain new tab on a phone', () => {
    page(link(`https://youtu.be/${YT}`))
    const { win } = load(
      {},
      fakeWindow({ matchMedia: () => ({ matches: false }), innerWidth: 390 }),
    )
    click(document.querySelector('.agnes-embed-open') as Element)
    expect(win.open).toHaveBeenCalledWith(`${PLAYER}?p=youtube&id=${YT}`, '_blank', 'noopener')
  })

  it('is a real button, so Enter and Space play it natively, and the links are outside it', () => {
    page(link(`https://youtu.be/${YT}`))
    load({})
    const open = document.querySelector('.agnes-embed-open') as HTMLElement
    expect(open.tagName).toBe('BUTTON')
    expect(open.getAttribute('type')).toBe('button')
    expect(open.querySelector('a')).toBeNull()
    expect(document.querySelectorAll('.agnes-embed-links a')).toHaveLength(2)
  })

  it('leaves modifier clicks and clicks on the links alone', () => {
    page(link(`https://youtu.be/${YT}`))
    const { win } = load({})
    const seen: boolean[] = []
    document.addEventListener('click', (event) => {
      seen.push(event.defaultPrevented)
      event.preventDefault()
    })
    const card = document.querySelector('.agnes-embed-card') as HTMLElement
    const open = card.querySelector('.agnes-embed-open') as Element
    click(open, { ctrlKey: true })
    click(open, { metaKey: true })
    click(open, { shiftKey: true })
    click(card.querySelector('a') as Element)
    click(card.querySelectorAll('a')[1] as Element)
    expect(win.open).not.toHaveBeenCalled()
    expect(seen).toEqual([false, false, false, false, false])
  })

  it('owns a plain click: no other document handler sees it', () => {
    page(link(`https://youtu.be/${YT}`))
    load({})
    const reached = vi.fn()
    document.addEventListener('click', reached)
    click(document.querySelector('.agnes-embed-open .agnes-embed-poster') as Element)
    expect(reached).not.toHaveBeenCalled()
  })

  it('does nothing without a usable player address', () => {
    page(link(`https://youtu.be/${YT}`))
    const { win } = load({ player: 'javascript:alert(1)' })
    click(document.querySelector('.agnes-embed-open') as Element)
    expect(win.open).not.toHaveBeenCalled()
    expect(document.querySelectorAll('.agnes-embed-card a')).toHaveLength(1)
  })
})

describe('cards inside Agnes', () => {
  it('asks the parent, naming its origin, and opens no window', () => {
    page(link(`https://www.figma.com/design/AbCdEfGhIjKlMnOpQr/X?node-id=1-2`, 'Mock'))
    const { win } = load({ mode: 'framed', parent: 'https://app.example.com' }, fakeWindow())
    click(document.querySelector('.agnes-embed-open') as Element)
    expect(win.open).not.toHaveBeenCalled()
    expect(win.parent.postMessage).toHaveBeenCalledWith(
      {
        type: 'agnes:embed-play',
        v: 1,
        provider: 'figma',
        fields: { id: 'AbCdEfGhIjKlMnOpQr', k: 'design', n: '1-2' },
        title: 'Mock',
      },
      'https://app.example.com',
    )
    expect(document.querySelectorAll('.agnes-embed-card a')).toHaveLength(1)
  })

  it('sends nothing when no parent origin is known', () => {
    page(link(`https://youtu.be/${YT}`))
    const { win } = load({ mode: 'framed', parent: '' })
    click(document.querySelector('.agnes-embed-open') as Element)
    expect(win.parent.postMessage).not.toHaveBeenCalled()
  })

  it('renders an inert card that says why it does nothing and has no play control', () => {
    page(link(`https://youtu.be/${YT}`))
    const { win } = load({ mode: 'inert', parent: 'https://app.example.com' })
    const card = document.querySelector('.agnes-embed-card') as HTMLElement
    expect(card.querySelector('button')).toBeNull()
    expect(card.querySelector('.agnes-embed-play')).toBeNull()
    expect(card.getAttribute('aria-disabled')).toBeNull()
    expect(card.textContent).toContain('Open the artifact to play')
    const css = document.querySelector('style[data-agnes-embed-style]')?.textContent ?? ''
    expect(css).not.toMatch(/(^|[^n])\.agnes-embed-open:(hover|focus-visible)/)
    expect(css).toContain('button.agnes-embed-open:hover')
    expect(css).not.toMatch(/(^|[^n])\.agnes-embed-open \{[^}]*cursor/)
    click(card)
    expect(win.open).not.toHaveBeenCalled()
    expect(win.parent.postMessage).not.toHaveBeenCalled()
  })
})

describe('Google frames', () => {
  const sheet = `https://docs.google.com/spreadsheets/d/${SHEET}/edit?gid=5`

  it('inserts the canonical frame and keeps a link when the page allows it', () => {
    page(link(sheet, 'Budget'))
    load({ google: 'on' })
    const frame = document.querySelector('.agnes-embed-frame iframe') as HTMLIFrameElement
    expect(frame.getAttribute('src')).toBe(
      `https://docs.google.com/spreadsheets/d/${SHEET}/preview?gid=5`,
    )
    expect(frame.getAttribute('title')).toBe('Google Sheets: Budget')
    expect(frame.getAttribute('loading')).toBe('lazy')
    const anchor = document.querySelector('a[data-agnes-embed]') as HTMLAnchorElement
    expect(anchor.textContent).toBe('Open on Google Sheets ↗ (opens in a new tab)')
    expect(anchor.getAttribute('href')).toBe(sheet)
  })

  it('shows only a link and a note when the page does not allow frames', () => {
    page(link(sheet, 'Budget'))
    load({ google: 'off' })
    expect(document.querySelector('iframe')).toBeNull()
    expect(document.body.textContent).toContain('Shown as a link on pages with live data')
    expect(document.querySelector('.agnes-embed-title')?.textContent).toBe('Budget ')
    const anchor = document.querySelector('a[data-agnes-embed]') as HTMLAnchorElement
    expect(anchor.textContent).toBe('Open on Google Sheets ↗ (opens in a new tab)')
    expect(anchor.getAttribute('target')).toBe('_blank')
    expect(anchor.getAttribute('rel')).toBe('noopener noreferrer')
    expect(anchor.getAttribute('href')).toBe(sheet)
  })

  it('names the real reason when the page is only a preview', () => {
    page(link(sheet, 'Budget'))
    load({ google: 'off', googleOff: 'preview' })
    expect(document.body.textContent).toContain('Open the artifact to see it')
    expect(document.body.textContent).not.toContain('live data')
    document.body.innerHTML = ''
    page(link(sheet, 'Budget'))
    load({ mode: 'inert', google: 'off', googleOff: 'preview' })
    expect(document.body.textContent).toContain('Open the artifact to see it')
  })

  it('never frames Google in an inert preview page', () => {
    page(link(sheet, 'Budget'))
    load({ mode: 'inert', google: 'off' })
    expect(document.querySelector('iframe')).toBeNull()
  })

  it('creates at most ten frames', () => {
    page(Array.from({ length: 14 }, () => link(sheet)).join(''))
    load({ google: 'on' })
    expect(document.querySelectorAll('iframe')).toHaveLength(10)
  })
})

describe('markers', () => {
  it('leaves an unsupported or unmarked link as it was', () => {
    page(
      `<a href="https://example.com/x" data-agnes-embed>other</a>` +
        `<a href="https://youtu.be/${YT}">unmarked</a>`,
    )
    load({})
    expect(document.querySelector('.agnes-embed-card')).toBeNull()
    expect(document.querySelectorAll('a')).toHaveLength(2)
    expect(document.querySelectorAll('a')[0]?.textContent).toBe('other')
  })

  it('is idempotent across the second pass at load', () => {
    page(link(`https://youtu.be/${YT}`))
    const { win } = load({})
    win.loadHandlers.forEach((handler) => handler())
    win.loadHandlers.forEach((handler) => handler())
    expect(document.querySelectorAll('.agnes-embed-card')).toHaveLength(1)
  })

  it('processes at most fifty markers', () => {
    page(Array.from({ length: 70 }, () => link(`https://youtu.be/${YT}`)).join(''))
    const { win } = load({})
    win.loadHandlers.forEach((handler) => handler())
    expect(document.querySelectorAll('.agnes-embed-card')).toHaveLength(50)
  })
})

describe('the review overlay reads play requests like the app does', () => {
  const mod: {
    exports: { readRequest: (d: unknown) => unknown; playerPath: (r: never) => string }
  } = {
    exports: {} as never,
  }
  new Function('module', 'document', 'window', REVIEW_HELPER)(mod, document, fakeWindow())

  const base = { type: 'agnes:embed-play', v: 1, title: 'T' }
  const cases: Array<Record<string, unknown>> = [
    { provider: 'youtube', fields: { id: YT } },
    { provider: 'vimeo', fields: { id: '76979871', h: '8272103f6e' } },
    { provider: 'loom', fields: { id: '0123456789abcdef'.repeat(2) } },
    { provider: 'figma', fields: { id: 'AbCdEfGhIjKlMnOpQr', k: 'proto', n: '3-4' } },
    { provider: 'google_sheets', fields: { id: SHEET } },
    { provider: 'google_docs', fields: { id: SHEET } },
    { provider: 'youtube', fields: { id: YT, extra: 'x' } },
    { provider: 'youtube', fields: { id: 'bad' } },
    { provider: 'youtube', fields: { id: `${YT}\n` } },
    { provider: 'figma', fields: { id: 'AbCdEfGhIjKlMnOpQr' } },
    { provider: 'figma', fields: { id: 'AbCdEfGhIjKlMnOpQr', k: 'file' } },
    { provider: 'youtube', fields: { id: YT }, title: 'x'.repeat(201) },
    { provider: 'youtube', fields: { id: YT }, title: '' },
    { provider: 'constructor', fields: { id: YT } },
    { provider: 'youtube', fields: [YT] },
    { provider: 'youtube', fields: { id: YT }, v: 2 },
  ]

  it.each(cases.map((c, i) => [i, c] as const))('case %s', (_i, extra) => {
    const data = { ...base, ...extra }
    const app = parseEmbedRequest(data)
    const review = mod.exports.readRequest(data) as { provider: string } | null
    expect(review === null).toBe(app === null)
    if (app && review) {
      expect(mod.exports.playerPath(review as never)).toBe(playerSrc('', app))
    }
  })
})
