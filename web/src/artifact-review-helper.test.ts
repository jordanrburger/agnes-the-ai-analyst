import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

const HELPER = readFileSync(
  join(__dirname, '..', '..', 'app', 'web', 'static', 'artifacts', 'review-helper.js'),
  'utf8',
)

type Listener = [EventTarget, string, EventListenerOrEventListenerObject]
const listeners: Listener[] = []

function track(target: EventTarget) {
  const original = target.addEventListener.bind(target)
  vi.spyOn(target, 'addEventListener').mockImplementation((type, listener, options) => {
    if (listener) listeners.push([target, type, listener])
    original(type, listener, options)
  })
}

const observers: MutationObserver[] = []
const NativeObserver = window.MutationObserver
let observed = false

class TrackedObserver extends NativeObserver {
  constructor(callback: MutationCallback) {
    super((records, observer) => {
      observed = true
      callback(records, observer)
    })
    observers.push(this)
  }
}

window.MutationObserver = TrackedObserver

afterEach(async () => {
  for (const observer of observers.splice(0)) observer.disconnect()
  if (observed) await new Promise((resolve) => setTimeout(resolve, 150))
  observed = false
  for (const [target, type, listener] of listeners.splice(0)) {
    target.removeEventListener(type, listener)
  }
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  document.head.innerHTML = ''
  document.body.innerHTML = ''
})

function selectAndCapture(html: string, select: (range: Range) => void, rendered: string) {
  document.body.innerHTML = html
  const range = document.createRange()
  select(range)
  const sent: { type: string; exact?: string }[] = []
  vi.spyOn(window, 'postMessage').mockImplementation((message: unknown) => {
    sent.push(message as { type: string; exact?: string })
  })
  vi.spyOn(window, 'getSelection').mockReturnValue({
    isCollapsed: false,
    rangeCount: 1,
    getRangeAt: () => range,
    toString: () => rendered,
  } as unknown as Selection)
  vi.spyOn(window, 'setTimeout').mockImplementation(((fn: () => void) => {
    fn()
    return 0
  }) as unknown as typeof window.setTimeout)
  const script = document.createElement('script')
  script.setAttribute('data-origin', 'https://reader.example')
  vi.spyOn(document, 'currentScript', 'get').mockReturnValue(script)
  track(document)
  track(window)
  new Function(HELPER)()
  document.dispatchEvent(new Event('mouseup'))
  return sent.filter((m) => m.type === 'pub-select').map((m) => m.exact)
}

describe('artifact review helper passage selection', () => {
  it('reports a keyboard selection in the viewer as finished once Shift is released', () => {
    document.body.innerHTML = '<p id="a">EMEA grew</p>'
    const range = document.createRange()
    range.selectNodeContents(document.querySelector('#a')!)
    const sent: { type: string; exact?: string; pending?: boolean }[] = []
    vi.spyOn(window, 'postMessage').mockImplementation((message: unknown) => {
      sent.push(message as { type: string; exact?: string; pending?: boolean })
    })
    vi.spyOn(window, 'getSelection').mockReturnValue({
      isCollapsed: false,
      rangeCount: 1,
      getRangeAt: () => range,
      toString: () => 'EMEA grew',
    } as unknown as Selection)
    const script = document.createElement('script')
    script.setAttribute('data-origin', 'https://reader.example')
    script.setAttribute('data-mode', 'viewer')
    vi.spyOn(document, 'currentScript', 'get').mockReturnValue(script)
    track(document)
    track(window)
    new Function(HELPER)()
    window.dispatchEvent(
      new MessageEvent('message', {
        data: { type: 'pub-config', comment: true, link: false },
        origin: 'https://reader.example',
        source: window.parent,
      }),
    )
    const finished = () =>
      sent.filter((m) => m.type === 'pub-select' && !m.pending).map((m) => m.exact)
    document.dispatchEvent(new KeyboardEvent('keyup', { key: 'ArrowRight', shiftKey: true }))
    expect(finished()).toEqual([])
    document.dispatchEvent(new KeyboardEvent('keyup', { key: 'Shift' }))
    expect(finished()).toEqual(['EMEA grew'])
  })

  it('quotes the source text when the selection boundary is an element', () => {
    const quotes = selectAndCapture(
      '<div id="t"><div class="k">OpenClaw Enterprise</div></div>',
      (range) => range.selectNodeContents(document.querySelector('#t')!),
      'OPENCLAW ENTERPRISE',
    )
    expect(quotes).toEqual(['OpenClaw Enterprise'])
  })

  it('quotes a plain text selection exactly', () => {
    const quotes = selectAndCapture(
      '<div id="t"><div id="a">OpenClaw Enterprise</div></div>',
      (range) => {
        const text = document.querySelector('#a')!.firstChild!
        range.setStart(text, 0)
        range.setEnd(text, 8)
      },
      'OPENCLAW',
    )
    expect(quotes).toEqual(['OpenClaw'])
  })
})

function loadWithAnchors(html: string, anchors: { tid: string; exact: string }[]) {
  document.body.innerHTML = html
  vi.spyOn(window, 'postMessage').mockImplementation(() => {})
  const script = document.createElement('script')
  script.setAttribute('data-origin', 'https://reader.example')
  vi.spyOn(document, 'currentScript', 'get').mockReturnValue(script)
  track(document)
  track(window)
  new Function(HELPER)()
  const send = (list: { tid: string; exact: string }[]) =>
    window.dispatchEvent(
      new MessageEvent('message', { data: { type: 'pub-anchors', anchors: list } }),
    )
  send(anchors)
  return send
}

describe('artifact review helper word reach', () => {
  it('stops at a paragraph edge and continues through inline markup', () => {
    document.body.innerHTML =
      '<div>Sonnet 5</div><p id="p"><b id="b">Vzn</b>ikne tvrzení</p><p>Za rohem</p>'
    const range = document.createRange()
    range.setStart(document.querySelector('#b')!.firstChild!, 0)
    range.setEnd(document.querySelector('#b')!.firstChild!, 3)
    const sent: { type: string; before?: number; after?: number }[] = []
    vi.spyOn(window, 'postMessage').mockImplementation((message: unknown) => {
      sent.push(message as { type: string })
    })
    vi.spyOn(window, 'getSelection').mockReturnValue({
      isCollapsed: false,
      rangeCount: 1,
      getRangeAt: () => range,
      toString: () => 'Vzn',
    } as unknown as Selection)
    vi.spyOn(window, 'setTimeout').mockImplementation(((fn: () => void) => {
      fn()
      return 0
    }) as unknown as typeof window.setTimeout)
    const script = document.createElement('script')
    script.setAttribute('data-origin', 'https://reader.example')
    vi.spyOn(document, 'currentScript', 'get').mockReturnValue(script)
    track(document)
    track(window)
    new Function(HELPER)()
    document.dispatchEvent(new Event('mouseup'))
    const picked = sent.find((m) => m.type === 'pub-select')!
    expect([picked.before, picked.after]).toEqual([0, 'ikne tvrzení'.length])
  })
})

describe('artifact review helper highlights', () => {
  it('keeps a highlight inside a flex item in the same flex item as its sentence', () => {
    const original = 'Every system connected: ERP, CRM and banks'
    const send = loadWithAnchors(`<ul><li id="i" style="display:flex">${original}</li></ul>`, [
      { tid: 't1', exact: 'Every system connected' },
      { tid: 't2', exact: 'ERP, CRM' },
    ])
    const item = document.querySelector('#i')!
    expect(item.childNodes).toHaveLength(1)
    expect(item.querySelectorAll('mark[data-pub-tid]')).toHaveLength(2)
    expect(item.textContent).toBe(original)

    send([])
    expect(item.innerHTML).toBe(original)
  })

  it('highlights text of an SVG drawing with SVG elements and restores it when cleared', () => {
    const drawing =
      '<svg><title>Slack DM map, Slack DM</title><text id="s" x="1">Chat, Slack DM, <tspan>agents</tspan></text>' +
      '<foreignObject><div id="f">Boxed label</div></foreignObject></svg>'
    const send = loadWithAnchors(`<div id="d">${drawing}</div>`, [
      { tid: 't1', exact: 'Slack DM, agents' },
      { tid: 't2', exact: 'Boxed' },
      { tid: 't3', exact: 'DM map' },
      { tid: 't4', exact: 'Slack DM' },
    ])
    const marks = [...document.querySelectorAll('#s [data-pub-tid="t1"]')]
    expect(marks.map((m) => m.textContent).join('')).toBe('Slack DM, agents')
    for (const mark of marks) expect(mark).toBeInstanceOf(SVGElement)
    expect(document.querySelector('#f mark[data-pub-tid="t2"]')!.textContent).toBe('Boxed')
    expect(document.querySelectorAll('[data-pub-tid="t3"]')).toHaveLength(0)
    expect(document.querySelector('#s [data-pub-tid="t4"]')!.textContent).toBe('Slack DM')
    expect(document.querySelectorAll('#s mark')).toHaveLength(0)

    send([])
    expect(document.querySelectorAll('[data-pub-tid]')).toHaveLength(0)
    expect(document.querySelector('#s')!.textContent).toBe('Chat, Slack DM, agents')
  })

  it('places a highlight in ordinary flow directly in its paragraph', () => {
    loadWithAnchors('<p id="p">Every system connected: ERP</p>', [{ tid: 't1', exact: 'system' }])
    expect(document.querySelector('mark[data-pub-tid="t1"]')!.parentElement!.id).toBe('p')
  })

  it('keeps table rows and list items intact when a quote crosses them', () => {
    const table =
      '<table><tbody><tr><td>Jiri</td><td>Owns the CDC test environment.</td></tr>' +
      '<tr><td>Roman</td><td>Worked on the key fixes.</td></tr></tbody></table>' +
      '<ul><li>First point</li><li>Second point</li></ul>'
    const anchors = [
      { tid: 't1', exact: 'environment.Roman' },
      { tid: 't2', exact: 'pointSecond' },
    ]
    const send = loadWithAnchors(table, anchors)
    send(anchors)
    send(anchors)
    expect(document.querySelectorAll('tr')).toHaveLength(2)
    expect(document.querySelectorAll('td')).toHaveLength(4)
    expect(document.querySelectorAll('li')).toHaveLength(2)
    expect(document.querySelectorAll('mark tr, mark td, mark li')).toHaveLength(0)
    const highlighted = [...document.querySelectorAll('mark[data-pub-tid="t1"]')]
    expect(highlighted.map((mark) => mark.textContent).join('')).toBe('environment.Roman')

    send([])
    expect(document.body.innerHTML).toBe(table)
  })

  it('leaves author elements in place when highlights are cleared', () => {
    const authored = '<pub-run class="callout">Important</pub-run> note'
    const send = loadWithAnchors(`<div id="d" style="display:flex">${authored}</div>`, [
      { tid: 't1', exact: 'note' },
    ])
    send([])
    expect(document.querySelector('#d')!.innerHTML).toBe(authored)
  })

  it('marks the chosen comment and fades the others until the choice is cleared', () => {
    loadWithAnchors('<p>Revenue grew while costs fell</p>', [
      { tid: 't1', exact: 'Revenue' },
      { tid: 't2', exact: 'costs' },
    ])
    const choose = (tid: string) =>
      window.dispatchEvent(new MessageEvent('message', { data: { type: 'pub-active', tid } }))
    const root = document.documentElement
    choose('t2')
    expect(root.classList.contains('pub-focus')).toBe(true)
    expect(
      document.querySelector('mark[data-pub-tid="t2"]')!.classList.contains('pub-active'),
    ).toBe(true)
    expect(
      document.querySelector('mark[data-pub-tid="t1"]')!.classList.contains('pub-active'),
    ).toBe(false)
    choose('')
    expect(root.classList.contains('pub-focus')).toBe(false)
    choose('missing')
    expect(root.classList.contains('pub-focus')).toBe(false)
  })
})

type Box = { top: number; bottom: number; left?: number; right?: number }

function stubBox(
  node: HTMLElement,
  box: { top: number; left: number; width: number; height: number },
) {
  node.getBoundingClientRect = () =>
    ({
      top: box.top,
      left: box.left,
      right: box.left + box.width,
      bottom: box.top + box.height,
      width: box.width,
      height: box.height,
    }) as DOMRect
  Object.defineProperty(node, 'clientWidth', { configurable: true, value: box.width })
  Object.defineProperty(node, 'clientHeight', { configurable: true, value: box.height })
}

function revealWith(boxes: Box[], wrap?: (html: string) => string, prepare?: () => void) {
  const parts = boxes.map((_, i) => `<p>Passage part ${i} of the thread.</p>`).join('')
  loadWithAnchors(
    wrap ? wrap(parts) : parts,
    boxes.map((_, i) => ({ tid: 't1', exact: `Passage part ${i}` })),
  )
  const scroll = vi.fn()
  const marks = Array.from(document.querySelectorAll<HTMLElement>('mark[data-pub-tid="t1"]'))
  expect(marks).toHaveLength(boxes.length)
  boxes.forEach(({ top, bottom, left = 10, right = 200 }, i) => {
    const mark = marks[i]!
    mark.getClientRects = () =>
      [
        { top, bottom, left, right, width: right - left, height: bottom - top },
      ] as unknown as DOMRectList
    mark.scrollIntoView = scroll
  })
  prepare?.()
  window.dispatchEvent(new MessageEvent('message', { data: { type: 'pub-reveal', tid: 't1' } }))
  return { scroll, marks }
}

describe('artifact review helper reveal', () => {
  it('does not scroll when the passage is already visible', () => {
    const { scroll, marks } = revealWith([{ top: 100, bottom: 120 }])
    expect(scroll).not.toHaveBeenCalled()
    expect(marks[0]!.classList.contains('pub-revealed')).toBe(true)
  })

  it('centres a passage that is off screen', () => {
    const { scroll, marks } = revealWith([{ top: 2000, bottom: 2020 }])
    expect(scroll).toHaveBeenCalledTimes(1)
    expect(scroll.mock.contexts[0]).toBe(marks[0])
    expect(scroll).toHaveBeenCalledWith({ block: 'center', inline: 'nearest', behavior: 'smooth' })
  })

  it('centres on the mark nearest the middle of a passage partly off screen', () => {
    const { scroll, marks } = revealWith([
      { top: 600, bottom: 620 },
      { top: 700, bottom: 720 },
      { top: 900, bottom: 920 },
    ])
    expect(scroll).toHaveBeenCalledTimes(1)
    expect(scroll.mock.contexts[0]).toBe(marks[1])
  })

  it('aligns the first mark of a passage taller than the viewport to the top', () => {
    const { scroll, marks } = revealWith([
      { top: -400, bottom: 300 },
      { top: 320, bottom: 1400 },
    ])
    expect(scroll).toHaveBeenCalledTimes(1)
    expect(scroll.mock.contexts[0]).toBe(marks[0])
    expect(scroll).toHaveBeenCalledWith({ block: 'start', inline: 'nearest', behavior: 'smooth' })
  })

  it('scrolls instantly when the reader prefers reduced motion', () => {
    vi.stubGlobal('matchMedia', (query: string) => ({
      matches: query.includes('reduce'),
      media: query,
    }))
    const { scroll } = revealWith([{ top: 2000, bottom: 2020 }])
    expect(scroll).toHaveBeenCalledWith({ block: 'center', inline: 'nearest', behavior: 'instant' })
  })

  it('scrolls to a passage that lies beyond the right edge of the frame', () => {
    const { scroll } = revealWith([{ top: 100, bottom: 120, left: 2000, right: 2100 }])
    expect(scroll).toHaveBeenCalledWith({ block: 'center', inline: 'nearest', behavior: 'smooth' })
  })

  it('scrolls to a passage clipped by a scrolling box inside the page', () => {
    const { scroll } = revealWith(
      [{ top: 400, bottom: 420 }],
      (html) => `<div id="box" style="overflow-x:auto;overflow-y:auto">${html}</div>`,
      () =>
        stubBox(document.querySelector<HTMLElement>('#box')!, {
          top: 0,
          left: 0,
          width: 800,
          height: 300,
        }),
    )
    expect(scroll).toHaveBeenCalledTimes(1)
  })

  it('does not scroll for a box that clips only sideways when the passage is below it on screen', () => {
    const { scroll } = revealWith(
      [{ top: 400, bottom: 420 }],
      (html) => `<div id="box" style="overflow-x:clip">${html}</div>`,
      () =>
        stubBox(document.querySelector<HTMLElement>('#box')!, {
          top: 0,
          left: 0,
          width: 800,
          height: 300,
        }),
    )
    expect(scroll).not.toHaveBeenCalled()
  })
})

describe('artifact review helper bilingual documents', () => {
  const RECT = [{ top: 2000, bottom: 2020, left: 10, right: 200, width: 190, height: 20 }]
  const BILINGUAL =
    '<p id="p"><span lang="cs">Ověření: Acme řekne ano.</span>' +
    '<span lang="en">Proof: Acme says yes.</span></p>'

  function showOnly(lang: string) {
    vi.spyOn(Element.prototype, 'getClientRects').mockImplementation(function (this: Element) {
      const holder = this.closest('[lang]')
      const hidden =
        holder && holder !== document.documentElement && holder.getAttribute('lang') !== lang
      return (hidden ? [] : RECT) as unknown as DOMRectList
    })
  }

  function anchoredMessages() {
    return vi
      .mocked(window.postMessage)
      .mock.calls.map(
        ([m]) => m as { type: string; tids?: string[]; translated?: Record<string, string> },
      )
      .filter((m) => m.type === 'pub-anchored')
  }

  it('highlights the shown translation of a passage quoted in the hidden language and scrolls to it', () => {
    showOnly('cs')
    loadWithAnchors(BILINGUAL, [{ tid: 't1', exact: 'Acme says yes' }])
    const czech = document.querySelector('[lang="cs"]')!
    const twins = [...czech.querySelectorAll('mark[data-pub-tid="t1"]')]
    expect(twins.map((m) => m.textContent).join('')).toBe('Ověření: Acme řekne ano.')
    expect(anchoredMessages().at(-1)).toEqual({
      type: 'pub-anchored',
      tids: ['t1'],
      translated: { t1: 'en' },
    })

    const scroll = vi.fn()
    vi.spyOn(HTMLElement.prototype, 'scrollIntoView').mockImplementation(scroll)
    window.dispatchEvent(new MessageEvent('message', { data: { type: 'pub-reveal', tid: 't1' } }))
    expect(scroll).toHaveBeenCalledTimes(1)
    expect(czech.contains(scroll.mock.contexts[0] as Node)).toBe(true)
  })

  it('keeps the translation marked so switching the language keeps the highlight', () => {
    showOnly('en')
    loadWithAnchors(BILINGUAL, [{ tid: 't1', exact: 'Acme says yes' }])
    expect(document.querySelectorAll('[lang="cs"] mark[data-pub-tid="t1"]').length).toBeGreaterThan(
      0,
    )
    expect(anchoredMessages().at(-1)!.translated).toEqual({})
  })

  it('leaves a foreign phrase shown beside its neighbour alone', () => {
    showOnly('')
    vi.mocked(Element.prototype.getClientRects).mockReturnValue(RECT as unknown as DOMRectList)
    loadWithAnchors(BILINGUAL, [{ tid: 't1', exact: 'Acme says yes' }])
    expect(document.querySelectorAll('[lang="cs"] mark')).toHaveLength(0)
    expect(anchoredMessages().at(-1)!.translated).toEqual({})
  })

  it('finds the translation once the document picks its language after the highlights', async () => {
    showOnly('')
    vi.mocked(Element.prototype.getClientRects).mockReturnValue(RECT as unknown as DOMRectList)
    loadWithAnchors(BILINGUAL, [{ tid: 't1', exact: 'Acme says yes' }])
    expect(document.querySelectorAll('[lang="cs"] mark')).toHaveLength(0)
    showOnly('cs')
    document.documentElement.classList.add('cs-chosen')
    await waitFor(() => expect(anchoredMessages().at(-1)!.translated).toEqual({ t1: 'en' }))
    expect(document.querySelectorAll('[lang="cs"] mark[data-pub-tid="t1"]').length).toBeGreaterThan(
      0,
    )
    document.documentElement.classList.remove('cs-chosen')
  })

  it('pairs each sentence with its own translation when a block holds several', () => {
    showOnly('cs')
    loadWithAnchors(
      '<div><p lang="cs">První.</p><p lang="en">First.</p>' +
        '<p lang="cs">Druhý.</p><p lang="en">Second.</p></div>',
      [{ tid: 't1', exact: 'Second.' }],
    )
    const twins = [...document.querySelectorAll('[lang="cs"] mark[data-pub-tid="t1"]')]
    expect(twins.map((m) => m.textContent)).toEqual(['Druhý.'])
  })

  it('opens the comment of the passage clicked when both languages carry comments', async () => {
    showOnly('cs')
    const opened: string[] = []
    loadWithAnchors(BILINGUAL, [
      { tid: 'on-cs', exact: 'Acme řekne ano' },
      { tid: 'on-en', exact: 'Acme says yes' },
    ])
    vi.mocked(window.postMessage).mockImplementation((message: unknown) => {
      const m = message as { type: string; tid?: string }
      if (m.type === 'pub-open' && m.tid) opened.push(m.tid)
    })
    const inner = document.querySelector(
      'mark[data-pub-tid="on-cs"]:not([data-pub-twin]) mark[data-pub-tid="on-en"][data-pub-twin]',
    )!
    inner.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    await new Promise((done) => window.setTimeout(done, 0))
    expect(opened).toEqual(['on-cs'])
  })

  it('ignores style changes on elements that hold no language', async () => {
    showOnly('')
    vi.mocked(Element.prototype.getClientRects).mockReturnValue(RECT as unknown as DOMRectList)
    loadWithAnchors(BILINGUAL + '<div id="spinner"></div>', [{ tid: 't1', exact: 'Acme says yes' }])
    const before = vi.mocked(Element.prototype.getClientRects).mock.calls.length
    const spinner = document.querySelector<HTMLElement>('#spinner')!
    for (let i = 0; i < 5; i++) spinner.style.transform = `rotate(${i}deg)`
    await new Promise((resolve) => setTimeout(resolve, 150))
    expect(vi.mocked(Element.prototype.getClientRects).mock.calls).toHaveLength(before)
  })

  it('highlights the translation of every paragraph a comment spans even when together they are long', () => {
    showOnly('cs')
    const long = (word: string) => `${word} `.repeat(500)
    loadWithAnchors(
      `<div><p lang="en">One.</p><p lang="en">Two.</p>` +
        `<p lang="cs">${long('jedna')}</p><p lang="cs">${long('dva')}</p></div>`,
      [{ tid: 't1', exact: 'One.Two.' }],
    )
    expect(document.querySelectorAll('[lang="cs"] mark[data-pub-tid="t1"]')).toHaveLength(2)
  })

  it('finds the translation of a paragraph when the quote crosses an inline phrase in a third language', () => {
    showOnly('cs')
    loadWithAnchors(
      '<p><span lang="cs">Máme pocit déjà vu z trhu.</span>' +
        '<span lang="en">We have a <i lang="fr">déjà vu</i> about the market.</span></p>',
      [{ tid: 't1', exact: 'a déjà vu about' }],
    )
    const twins = [...document.querySelectorAll('[lang="cs"] mark[data-pub-tid="t1"]')]
    expect(twins.map((m) => m.textContent).join('')).toBe('Máme pocit déjà vu z trhu.')
  })

  it('highlights only the translation of the paragraph read when a selection crossed a hidden one', () => {
    showOnly('en')
    loadWithAnchors(
      '<div><p lang="en">Alpha one.</p><p lang="cs">Alfa jedna.</p>' +
        '<p lang="en">Beta two.</p><p lang="cs">Beta dva.</p></div>',
      [{ tid: 't1', exact: 'one.Alfa jedna.Beta' }],
    )
    const alpha = document.querySelectorAll('p')[0]!
    expect([...alpha.querySelectorAll('mark[data-pub-twin]')]).toHaveLength(0)
    const twins = [...document.querySelectorAll('mark[data-pub-tid="t1"][data-pub-twin]')]
    expect(twins.map((m) => m.textContent).join('')).toBe('Alfa jedna.Beta dva.')
  })

  it('keeps a Czech comment clickable where an English selection crossed its hidden paragraph', async () => {
    showOnly('cs')
    const opened: string[] = []
    loadWithAnchors(
      '<div><p lang="en">Alpha one.</p><p lang="cs">Alfa jedna.</p>' +
        '<p lang="en">Beta two.</p><p lang="cs">Beta dva.</p></div>',
      [
        { tid: 'on-cs', exact: 'Alfa jedna.' },
        { tid: 'cross', exact: 'one.Alfa jedna.Beta' },
      ],
    )
    vi.mocked(window.postMessage).mockImplementation((message: unknown) => {
      const m = message as { type: string; tid?: string }
      if (m.type === 'pub-open' && m.tid) opened.push(m.tid)
    })
    const inner = document.querySelector(
      'p[lang="cs"] mark[data-pub-tid="on-cs"]:not([data-pub-twin]) mark[data-pub-tid="cross"]',
    )!
    inner.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    await new Promise((done) => window.setTimeout(done, 0))
    expect(opened).toEqual(['on-cs'])
  })

  it('retries a selection across paragraphs once its last translation appears', async () => {
    showOnly('en')
    loadWithAnchors(
      '<div><p lang="en">Alpha one.</p><p lang="cs">Alfa jedna.</p>' +
        '<p lang="en">Beta two.</p><p lang="cs" id="late"></p></div>',
      [{ tid: 't1', exact: 'one.Alfa jedna.Beta' }],
    )
    expect(document.querySelectorAll('mark[data-pub-twin]')).toHaveLength(0)
    document.querySelector('#late')!.textContent = 'Beta dva.'
    showOnly('cs')
    document.documentElement.classList.add('cs-chosen')
    await waitFor(() =>
      expect(document.querySelector('#late mark[data-pub-tid="t1"][data-pub-twin]')).not.toBeNull(),
    )
    document.documentElement.classList.remove('cs-chosen')
  })

  it('lists comments in the order the reader sees them, translations included', () => {
    showOnly('cs')
    loadWithAnchors(
      '<div><p lang="en">One.</p><p lang="en">Two.</p>' +
        '<p lang="cs">Jedna.</p><p lang="cs">Dvě.</p></div>',
      [
        { tid: 'later', exact: 'Two.' },
        { tid: 'first', exact: 'Jedna.' },
      ],
    )
    expect(anchoredMessages().at(-1)!.tids).toEqual(['first', 'later'])
  })

  it('keeps the original order when both languages are shown again', async () => {
    showOnly('cs')
    loadWithAnchors(
      '<div><p lang="en">One.</p><p lang="en">Two.</p>' +
        '<p lang="cs">Jedna.</p><p lang="cs">Dvě.</p></div>',
      [
        { tid: 'later', exact: 'Two.' },
        { tid: 'first', exact: 'Jedna.' },
      ],
    )
    vi.mocked(Element.prototype.getClientRects).mockReturnValue(RECT as unknown as DOMRectList)
    document.documentElement.classList.add('both-shown')
    await waitFor(() => expect(anchoredMessages().at(-1)!.tids).toEqual(['later', 'first']))
    document.documentElement.classList.remove('both-shown')
  })

  it('reorders the comments when a wider window shows both languages', async () => {
    showOnly('cs')
    loadWithAnchors(
      '<div><p lang="en">One.</p><p lang="en">Two.</p>' +
        '<p lang="cs">Jedna.</p><p lang="cs">Dvě.</p></div>',
      [
        { tid: 'later', exact: 'Two.' },
        { tid: 'first', exact: 'Jedna.' },
      ],
    )
    vi.mocked(Element.prototype.getClientRects).mockReturnValue(RECT as unknown as DOMRectList)
    window.dispatchEvent(new Event('resize'))
    await waitFor(() => expect(anchoredMessages().at(-1)!.tids).toEqual(['later', 'first']))
  })

  it('highlights the translation of every paragraph a comment spans', () => {
    showOnly('cs')
    loadWithAnchors(
      '<div><p lang="en">One.</p><p lang="en">Two.</p>' +
        '<p lang="cs">Jedna.</p><p lang="cs">Dvě.</p></div>',
      [{ tid: 't1', exact: 'One.Two.' }],
    )
    const twins = [...document.querySelectorAll('[lang="cs"] mark[data-pub-tid="t1"]')]
    expect(twins.map((m) => m.textContent)).toEqual(['Jedna.', 'Dvě.'])
  })

  it('does not guess a translation from document position when the languages sit apart', () => {
    showOnly('cs')
    loadWithAnchors(
      '<section><p lang="en">Delivery.</p><p lang="en">Pricing.</p></section>' +
        '<section><p lang="cs">Ceny.</p><p lang="cs">Dodání.</p></section>',
      [{ tid: 't1', exact: 'Delivery.' }],
    )
    expect(document.querySelectorAll('[lang="cs"] mark')).toHaveLength(0)
  })

  it('finds the translation when the document hides a language section later', async () => {
    showOnly('')
    vi.mocked(Element.prototype.getClientRects).mockReturnValue(RECT as unknown as DOMRectList)
    loadWithAnchors(BILINGUAL, [{ tid: 't1', exact: 'Acme says yes' }])
    showOnly('cs')
    document.querySelector('[lang="en"]')!.setAttribute('hidden', '')
    await waitFor(() => expect(anchoredMessages().at(-1)!.translated).toEqual({ t1: 'en' }))
  })

  it('restores the document when the highlights are cleared', () => {
    showOnly('cs')
    const send = loadWithAnchors(BILINGUAL, [{ tid: 't1', exact: 'Acme says yes' }])
    send([])
    expect(document.body.innerHTML).toBe(BILINGUAL)
  })
})
