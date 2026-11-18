import { readFileSync } from 'node:fs'
import { join } from 'node:path'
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

afterEach(() => {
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
      (html) => `<div id="box" style="overflow:auto">${html}</div>`,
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

describe('artifact review helper comment chip inset', () => {
  type Inset = { data: unknown; source?: MessageEventSource | null; origin?: string }
  function chipLeft(insets: Inset[], after: Inset[] = []) {
    document.body.innerHTML = '<p id="p">OpenClaw Enterprise</p>'
    const range = document.createRange()
    const text = document.querySelector('#p')!.firstChild!
    range.setStart(text, 0)
    range.setEnd(text, 8)
    range.getBoundingClientRect = () =>
      ({ top: 100, bottom: 120, left: 840, right: 900, width: 60, height: 20 }) as DOMRect
    vi.spyOn(window, 'postMessage').mockImplementation(() => {})
    vi.spyOn(window, 'getSelection').mockReturnValue({
      isCollapsed: false,
      rangeCount: 1,
      getRangeAt: () => range,
      toString: () => 'OpenClaw',
    } as unknown as Selection)
    vi.spyOn(window, 'setTimeout').mockImplementation(((fn: () => void) => {
      fn()
      return 0
    }) as unknown as typeof window.setTimeout)
    vi.spyOn(document.documentElement, 'clientWidth', 'get').mockReturnValue(1000)
    const script = document.createElement('script')
    script.setAttribute('data-origin', 'https://reader.example')
    script.setAttribute('data-mode', 'viewer')
    vi.spyOn(document, 'currentScript', 'get').mockReturnValue(script)
    track(document)
    track(window)
    new Function(HELPER)()
    const fromParent = { source: window.parent, origin: 'https://reader.example' }
    window.dispatchEvent(
      new MessageEvent('message', { ...fromParent, data: { type: 'pub-config', comment: true } }),
    )
    for (const inset of insets) {
      window.dispatchEvent(new MessageEvent('message', { ...fromParent, ...inset }))
    }
    document.dispatchEvent(new Event('mouseup'))
    for (const inset of after) {
      window.dispatchEvent(new MessageEvent('message', { ...fromParent, ...inset }))
    }
    const chip = document.querySelector<HTMLElement>('[data-pub-chip]')
    expect(chip).not.toBeNull()
    return parseFloat(chip!.style.left)
  }

  it('ignores an inset that is not a finite number or not from the parent', () => {
    const left = chipLeft([
      { data: { type: 'pub-inset', right: '300' } },
      { data: { type: 'pub-inset', right: Number.NaN } },
      { data: { type: 'pub-inset', right: Number.POSITIVE_INFINITY } },
      { data: { type: 'pub-inset', right: 300 }, source: null },
      { data: { type: 'pub-inset', right: 300 }, origin: 'https://evil.example' },
    ])
    expect(left).toBe(860)
  })

  it('keeps the chip left of the strip the panel covers', () => {
    expect(chipLeft([{ data: { type: 'pub-inset', right: 300 } }])).toBe(590)
  })

  it('moves a chip already on screen when the panel opens over it', () => {
    expect(chipLeft([], [{ data: { type: 'pub-inset', right: 300 } }])).toBe(590)
  })
})
