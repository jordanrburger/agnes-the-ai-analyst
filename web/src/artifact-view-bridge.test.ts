import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { afterEach, describe, expect, it, vi } from 'vitest'

const BRIDGE = readFileSync(
  join(__dirname, '..', '..', 'app', 'web', 'static', 'artifacts', 'view-bridge.js'),
  'utf8',
)

const MAIN = 'https://agnes.example'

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
  document.body.innerHTML = ''
})

function start(): Window {
  const holder = document.createElement('iframe')
  document.body.append(holder)
  const parent = holder.contentWindow!
  vi.spyOn(window, 'parent', 'get').mockReturnValue(parent as Window & typeof globalThis)
  const script = document.createElement('script')
  script.setAttribute('data-origin', MAIN)
  script.setAttribute('data-reader', 'https://reader.example')
  vi.spyOn(document, 'currentScript', 'get').mockReturnValue(script)
  track(window)
  track(document)
  new Function(BRIDGE)()
  return parent
}

function send(source: Window, origin: string, data: unknown) {
  window.dispatchEvent(new MessageEvent('message', { data, source, origin }))
}

describe('view bridge section anchors', () => {
  it('scrolls to a section only when its own viewer asks for a valid id', () => {
    document.body.innerHTML = '<h2 id="totals">Totals</h2>'
    const scroll = vi.fn()
    document.getElementById('totals')!.scrollIntoView = scroll
    const parent = start()
    send(window, MAIN, { type: 'pub-anchor', anchor: 'totals' })
    send(parent, 'https://evil.example', { type: 'pub-anchor', anchor: 'totals' })
    send(parent, MAIN, { type: 'pub-anchor', anchor: 'totals"]' })
    send(parent, MAIN, { type: 'pub-anchor', anchor: 'missing' })
    expect(scroll).not.toHaveBeenCalled()
    send(parent, MAIN, { type: 'pub-anchor', anchor: 'totals' })
    expect(scroll).toHaveBeenCalledTimes(1)
  })
})
