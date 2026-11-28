import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  Budget,
  bpReport,
  frameMessage,
  framePassage,
  navigateRequest,
  openHref,
  openRequest,
  parseBpEdge,
  parseBpMarks,
  samePageLink,
  postToFrame,
  spaceTrailFor,
  userActivation,
} from './bridge'

const READER = 'https://artifacts.example.com'

function frame(): HTMLIFrameElement {
  const node = document.createElement('iframe')
  document.body.append(node)
  return node
}

afterEach(() => {
  document.body.innerHTML = ''
  vi.unstubAllGlobals()
})

describe('frameMessage', () => {
  it('takes a message only from the reading frame, which a sandbox gives an opaque origin', () => {
    const reading = frame()
    const other = frame()
    const data = { type: 'pub-data' }
    const at = (source: Window | null, origin: string) =>
      frameMessage(new MessageEvent('message', { data, source, origin }), reading)
    expect(at(reading.contentWindow, 'null')).toEqual(data)
    expect(at(other.contentWindow, 'null')).toBeNull()
    expect(at(window, 'null')).toBeNull()
    expect(at(reading.contentWindow, READER)).toBeNull()
    expect(at(reading.contentWindow, 'https://evil.example.com')).toBeNull()
    expect(at(reading.contentWindow, '')).toBeNull()
    expect(frameMessage(new MessageEvent('message', { data, source: null }), null)).toBeNull()
  })
})

describe('postToFrame', () => {
  it('posts to that frame’s window only, with no origin to target', () => {
    const reading = frame()
    const send = vi.spyOn(reading.contentWindow!, 'postMessage')
    expect(postToFrame(reading, { type: 'pub-nav-ready' })).toBe(true)
    expect(send).toHaveBeenCalledWith({ type: 'pub-nav-ready' }, '*')
    expect(postToFrame(null, { type: 'pub-nav-ready' })).toBe(false)
  })
})

describe('navigateRequest', () => {
  it('rebuilds a destination from validated ids only', () => {
    expect(
      navigateRequest({ type: 'pub-navigate', share: 's1', page: 'ap_1', page_version: 3 }),
    ).toEqual({ share: 's1', page: 'ap_1', pageVersion: 3, version: null, anchor: null })
    expect(
      navigateRequest({ type: 'pub-navigate', share: 's1', version: 2, anchor: 'totals' }),
    ).toMatchObject({ share: 's1', version: 2, anchor: 'totals' })
  })

  it('refuses URLs, script, bad ids, bad versions and bad anchors', () => {
    for (const msg of [
      { type: 'pub-navigate', share: 'javascript:alert(1)' },
      { type: 'pub-navigate', share: 'https://evil.example.com/p/s1' },
      { type: 'pub-navigate', share: 's1/raw' },
      { type: 'pub-navigate', share: 's1', version: 0 },
      { type: 'pub-navigate', share: 's1', version: '2' },
      { type: 'pub-navigate', share: 's1', page: '../x' },
      { type: 'pub-navigate', share: 's1', anchor: 'a b' },
      { type: 'pub-navigate', share: 's1', anchor: '"><img>' },
      { type: 'pub-navigate', href: 'https://artifacts.example.com/p/s1' },
      { type: 'pub-data', share: 's1' },
    ])
      expect(navigateRequest(msg)).toBeNull()
  })
})

describe('openRequest', () => {
  const APP = 'https://agnes.example.com'
  const open = (path: unknown) => openRequest({ type: 'pub-app-link', path }, APP)

  it('opens a path of the app itself', () => {
    expect(open('/artifacts/abc?page=p1#top')).toBe(`${APP}/artifacts/abc?page=p1#top`)
  })

  it('refuses another origin, a protocol-relative or backslash path, control characters and an over-long path', () => {
    expect(open('//evil.com')).toBeNull()
    expect(open('https://evil.com')).toBeNull()
    expect(open('/\\evil')).toBeNull()
    expect(open('/\tx')).toBeNull()
    expect(open(`/${'a'.repeat(2048)}`)).toBeNull()
    expect(open('')).toBeNull()
    expect(open(42)).toBeNull()
    expect(openRequest({ type: 'pub-navigate', path: '/artifacts' }, APP)).toBeNull()
    expect(openRequest({ type: 'pub-open', tid: 't1' }, APP)).toBeNull()
  })
})

describe('samePageLink', () => {
  const shell = (key: string) => key === 'pd-comments-section'

  it('reveals a document section, hands a shell hash to the shell, and clears a stale section', () => {
    expect(samePageLink('#intro', '#totals', shell)).toEqual({ kind: 'section', anchor: 'totals' })
    expect(samePageLink('#totals', '#totals', shell)).toEqual({ kind: 'section', anchor: 'totals' })
    expect(samePageLink('#intro', '#pd-comments-section', shell)).toEqual({
      kind: 'shell',
      hash: '#pd-comments-section',
    })
    expect(samePageLink('#intro', '#pd-overview', shell)).toEqual({
      kind: 'section',
      anchor: 'pd-overview',
    })
    expect(samePageLink('#intro', '', shell)).toEqual({ kind: 'clear' })
    expect(samePageLink('#pd-comments-section', '', shell)).toEqual({ kind: 'none' })
    expect(samePageLink('', '', shell)).toEqual({ kind: 'none' })
    expect(samePageLink('#intro', '#2026', shell)).toEqual({ kind: 'section', anchor: '2026' })
    expect(samePageLink('#intro', '#table.1', shell)).toEqual({
      kind: 'section',
      anchor: 'table.1',
    })
    expect(samePageLink('#intro', '#rv-thread-t1', shell)).toEqual({ kind: 'none' })
    expect(samePageLink('#intro', '#9"]', shell)).toEqual({ kind: 'none' })
  })
})

describe('openHref', () => {
  it('opens another artifact through the access-checked probe with the shell’s own space trail', () => {
    const request = {
      share: 's2',
      page: null,
      pageVersion: null,
      version: 4,
      anchor: 'rv-thread-t1',
    }
    expect(openHref(request, ['sp1', 'sp2'])).toBe(
      '/artifacts/open?share=s2&version=4&comments=1&space=sp2&space_path=sp1%2Csp2#rv-thread-t1',
    )
  })

  it('extends the trail by the current space and cuts it at an ancestor target', () => {
    expect(spaceTrailFor(['r'], { shareId: 'sp', isSpace: true }, 'x')).toEqual(['r', 'sp'])
    expect(spaceTrailFor(['r'], { shareId: 'doc', isSpace: false }, 'x')).toEqual(['r'])
    expect(spaceTrailFor(['r', 'sp'], { shareId: 'doc', isSpace: false }, 'sp')).toEqual(['r'])
  })
})

describe('userActivation', () => {
  it('reports unknown where the browser cannot tell', () => {
    vi.stubGlobal('navigator', {})
    expect(userActivation()).toBe('unknown')
    vi.stubGlobal('navigator', { userActivation: { isActive: false } })
    expect(userActivation()).toBe('inactive')
    vi.stubGlobal('navigator', { userActivation: { isActive: true } })
    expect(userActivation()).toBe('active')
  })
})

describe('Budget', () => {
  it('allows a fixed number of reads per window and says when the next one is free', () => {
    let now = 0
    const budget = new Budget(2, 1000, () => now)
    expect(budget.take()).toBe(true)
    now = 100
    expect(budget.take()).toBe(true)
    expect(budget.take()).toBe(false)
    expect(budget.nextAt()).toBe(1000)
    now = 1000
    expect(budget.take()).toBe(true)
  })
})

describe('framePassage', () => {
  it('widens a rough selection to whole words and keeps the context around it', () => {
    expect(
      framePassage({
        type: 'pub-comment',
        exact: 'iring remains our f',
        prefix: 'In Q4, APAC h',
        suffix: 'ocus, and don’t stop.',
      }),
    ).toEqual({
      exact: 'hiring remains our focus',
      prefix: 'In Q4, APAC ',
      suffix: ', and don’t stop.',
    })
    expect(
      framePassage({
        type: 'pub-comment',
        exact: ' and do',
        prefix: 'focus,',
        suffix: 'n’t stop.',
      }),
    ).toEqual({ exact: 'and don’t', prefix: 'focus, ', suffix: ' stop.' })
  })

  it('does not take a word from a neighbouring paragraph', () => {
    expect(
      framePassage({
        type: 'pub-select',
        exact: 'Vznikne tvrzení',
        prefix: 'Sonnet 5',
        suffix: 'Za',
        before: 0,
        after: 0,
      }),
    ).toEqual({ exact: 'Vznikne tvrzení', prefix: 'Sonnet 5', suffix: 'Za' })
  })
})

const SID = 'bs_0123456789abcdef'

describe('parseBpMarks', () => {
  it('takes well-formed sentence marks', () => {
    expect(
      parseBpMarks({
        type: 'pub-bp-marks',
        marks: [
          { sid: SID, top: 40.5 },
          { sid: SID, top: 0 },
        ],
      }),
    ).toEqual([
      { sid: SID, top: 40.5 },
      { sid: SID, top: 0 },
    ])
  })

  it('rejects marks with a bad sentence id', () => {
    expect(parseBpMarks({ type: 'pub-bp-marks', marks: [{ sid: 'mem_1', top: 3 }] })).toBeNull()
    expect(
      parseBpMarks({ type: 'pub-bp-marks', marks: [{ sid: 'bs_0123456789ABCDEF', top: 3 }] }),
    ).toBeNull()
  })

  it('rejects a position that is not a finite number at or below the top of the page', () => {
    for (const top of [-1, Number.NaN, Number.POSITIVE_INFINITY, '40', null])
      expect(parseBpMarks({ type: 'pub-bp-marks', marks: [{ sid: SID, top }] })).toBeNull()
  })

  it('rejects more than 2,000 marks, another message type and a missing list', () => {
    const many = Array.from({ length: 2001 }, () => ({ sid: SID, top: 1 }))
    expect(parseBpMarks({ type: 'pub-bp-marks', marks: many })).toBeNull()
    expect(parseBpMarks({ type: 'pub-bp-marks', marks: many.slice(1) })).toHaveLength(2000)
    expect(parseBpMarks({ type: 'pub-scroll', marks: [{ sid: SID, top: 1 }] })).toBeNull()
    expect(parseBpMarks({ type: 'pub-bp-marks', marks: 'x' })).toBeNull()
  })

  it('keeps only the id and the position of a mark', () => {
    expect(
      parseBpMarks({ type: 'pub-bp-marks', marks: [{ sid: SID, top: 2, text: '<b>x</b>' }] }),
    ).toEqual([{ sid: SID, top: 2 }])
  })
})

describe('parseBpEdge', () => {
  it('takes the right edge of the text column when it is a sane width', () => {
    expect(parseBpEdge({ type: 'pub-bp-marks', edge: 812 })).toBe(812)
    expect(parseBpEdge({ type: 'pub-bp-marks', edge: -4 })).toBeNull()
    expect(parseBpEdge({ type: 'pub-bp-marks', edge: 1e9 })).toBeNull()
    expect(parseBpEdge({ type: 'pub-bp-marks' })).toBeNull()
  })
})

describe('bpReport', () => {
  it('asks for marks with no sentences when the list has not loaded', () => {
    expect(bpReport(null)).toEqual({ type: 'pub-bp-report' })
  })

  it('sends the sentences in order as sid and text', () => {
    expect(
      bpReport([
        { id: SID, text: 'Revenue is booked monthly.' },
        { id: 'bs_fedcba9876543210', text: 'Same.' },
      ]),
    ).toEqual({
      type: 'pub-bp-report',
      sentences: [
        { sid: SID, text: 'Revenue is booked monthly.' },
        { sid: 'bs_fedcba9876543210', text: 'Same.' },
      ],
    })
  })

  it('drops bad ids and empty text, cuts long text and keeps at most 2,000 sentences', () => {
    const report = bpReport([
      { id: 'mem_1', text: 'x' },
      { id: SID, text: '' },
      { id: SID, text: 'y'.repeat(2500) },
      ...Array.from({ length: 2100 }, () => ({ id: SID, text: 'z' })),
    ])
    const sentences = report.sentences as { sid: string; text: string }[]
    expect(sentences).toHaveLength(2000)
    expect(sentences[0]).toEqual({ sid: SID, text: 'y'.repeat(2000) })
  })
})
