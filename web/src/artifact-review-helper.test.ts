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
  it('keeps a highlight inside a flex item as one run of text', () => {
    const send = loadWithAnchors(
      '<ul><li id="i" style="display:flex">Every system connected: ERP, CRM and banks</li></ul>',
      [
        { tid: 't1', exact: 'Every system connected' },
        { tid: 't2', exact: 'ERP, CRM' },
      ],
    )
    const item = document.querySelector('#i')!
    expect(item.childNodes).toHaveLength(1)
    expect(item.firstElementChild!.matches('span[data-pub-run]')).toBe(true)
    expect(item.querySelectorAll('mark[data-pub-tid]')).toHaveLength(2)
    expect(item.textContent).toBe('Every system connected: ERP, CRM and banks')

    send([])
    expect(item.innerHTML).toBe('Every system connected: ERP, CRM and banks')
  })

  it('leaves a highlight in ordinary flow unwrapped', () => {
    loadWithAnchors('<p id="p">Every system connected: ERP</p>', [{ tid: 't1', exact: 'system' }])
    expect(document.querySelector('#p')!.innerHTML).toBe(
      'Every <mark data-pub-tid="t1">system</mark> connected: ERP',
    )
  })
})
