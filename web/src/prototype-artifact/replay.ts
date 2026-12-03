import './host'
import { userJustActed } from './activity'
import { createMarks, type Marks } from './marks'
import { explainLockedComposers } from './composerNote'
import { createReplay, type Recording, type Replay } from './recording'
import { createStage } from './stage'

const RECORDING_ID = 'agnes-prototype-recording'
const MISSING_IMAGE = 'data:,'

class MemoryStorage implements Storage {
  private items = new Map<string, string>()
  get length() {
    return this.items.size
  }
  clear() {
    this.items.clear()
  }
  getItem(key: string) {
    return this.items.get(String(key)) ?? null
  }
  key(index: number) {
    return [...this.items.keys()][index] ?? null
  }
  removeItem(key: string) {
    this.items.delete(String(key))
  }
  setItem(key: string, value: string) {
    this.items.set(String(key), String(value))
  }
}

const readRecording = (): Recording => {
  const text = document.getElementById(RECORDING_ID)?.textContent
  if (!text) throw new Error(`#${RECORDING_ID} is missing`)
  return JSON.parse(text) as Recording
}

const shimStorage = () => {
  for (const name of ['localStorage', 'sessionStorage'] as const) {
    Object.defineProperty(window, name, { configurable: true, value: new MemoryStorage() })
  }
  let cookies = ''
  Object.defineProperty(document, 'cookie', {
    configurable: true,
    get: () => cookies,
    set: (value: string) => {
      cookies = [cookies, String(value).split(';')[0]].filter(Boolean).join('; ')
    },
  })
}

const requestBody = async (request: Request): Promise<string> => {
  if (request.method === 'GET' || request.method === 'HEAD') return ''
  try {
    return await request.clone().text()
  } catch {
    return ''
  }
}

const shimFetch = (replay: Replay) => {
  const fetchReplay = async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const request = new Request(input, init)
    return replay.answer(request.method, request.url, await requestBody(request))
  }
  window.fetch = fetchReplay
}

const shimXhr = (replay: Replay) => {
  class ReplayXhr extends EventTarget {
    static readonly UNSENT = 0
    static readonly OPENED = 1
    static readonly HEADERS_RECEIVED = 2
    static readonly LOADING = 3
    static readonly DONE = 4
    readyState = 0
    status = 0
    statusText = ''
    responseText = ''
    responseType: XMLHttpRequestResponseType = ''
    response: unknown = ''
    responseURL = ''
    timeout = 0
    withCredentials = false
    upload = new EventTarget()
    onreadystatechange: ((event: Event) => void) | null = null
    onload: ((event: Event) => void) | null = null
    onloadend: ((event: Event) => void) | null = null
    onerror: ((event: Event) => void) | null = null
    private method = 'GET'
    private url = ''
    private headers = new Headers()
    open(method: string, url: string | URL) {
      this.method = method.toUpperCase()
      this.url = new URL(url, document.baseURI).href
      this.readyState = 1
    }
    setRequestHeader() {}
    overrideMimeType() {}
    abort() {}
    getResponseHeader(name: string) {
      return this.headers.get(name)
    }
    getAllResponseHeaders() {
      return [...this.headers.entries()].map(([key, value]) => `${key}: ${value}`).join('\r\n')
    }
    send(body?: Document | XMLHttpRequestBodyInit | null) {
      const text = typeof body === 'string' ? body : ''
      void replay.answer(this.method, this.url, text).then(async (answer) => {
        this.status = answer.status
        this.statusText = answer.statusText
        this.headers = answer.headers
        this.responseURL = this.url
        this.responseText = await answer.text()
        this.response =
          this.responseType === 'json' ? safeJson(this.responseText) : this.responseText
        this.readyState = 4
        this.fire('readystatechange', this.onreadystatechange)
        this.fire('load', this.onload)
        this.fire('loadend', this.onloadend)
      })
    }
    private fire(type: string, handler: ((event: Event) => void) | null) {
      const event = new Event(type)
      handler?.call(this, event)
      this.dispatchEvent(event)
    }
  }
  Object.defineProperty(window, 'XMLHttpRequest', { configurable: true, value: ReplayXhr })
}

const safeJson = (text: string): unknown => {
  try {
    return JSON.parse(text)
  } catch {
    return null
  }
}

const shimStreams = (marks: Marks) => {
  class SilentStream extends EventTarget {
    static readonly CONNECTING = 0
    static readonly OPEN = 1
    static readonly CLOSING = 2
    static readonly CLOSED = 3
    readyState = 0
    readonly url: string
    onmessage: ((event: Event) => void) | null = null
    onerror: ((event: Event) => void) | null = null
    onopen: ((event: Event) => void) | null = null
    onclose: ((event: Event) => void) | null = null
    constructor(url: string | URL, opens: boolean) {
      super()
      this.url = String(url)
      marks.add(
        'simulated',
        'live answers are off in the prototype, so chat and agents cannot reply',
        {
          quiet: !userJustActed(),
          detail: new URL(this.url, document.baseURI).pathname,
        },
      )
      if (opens) window.setTimeout(() => this.open(), 0)
    }
    private open() {
      if (this.readyState !== 0) return
      this.readyState = 1
      const event = new Event('open')
      this.onopen?.call(this, event)
      this.dispatchEvent(event)
    }
    close() {
      this.readyState = 3
    }
    send() {
      marks.add('simulated', 'this needs a live server, so nothing was sent or saved', {
        quiet: true,
        detail: `live connection ${new URL(this.url, document.baseURI).pathname}`,
      })
    }
  }
  class SilentEventSource extends SilentStream {
    constructor(url: string | URL) {
      super(url, false)
    }
  }
  class SilentSocket extends SilentStream {
    constructor(url: string | URL) {
      super(url, true)
    }
  }
  Object.defineProperty(window, 'EventSource', { configurable: true, value: SilentEventSource })
  Object.defineProperty(window, 'WebSocket', { configurable: true, value: SilentSocket })
  Object.defineProperty(navigator, 'sendBeacon', { configurable: true, value: () => true })
}

const sameHostPath = (value: string): URL | null => {
  try {
    const url = new URL(value, document.baseURI)
    return url.host === location.host && url.protocol === location.protocol ? url : null
  } catch {
    return null
  }
}

const frameAttribute = (element: Element, name: string) =>
  element instanceof HTMLIFrameElement && (name === 'src' || name === 'srcdoc')

const blockFrame = (frame: HTMLIFrameElement, value: string, marks: Marks) => {
  const url = sameHostPath(value)
  frame.dataset.prototypeBlocked = value
  marks.add('not-recorded', 'an embedded document cannot be shown in the prototype', {
    detail: url?.pathname ?? 'frame',
  })
}

const shimFrames = (marks: Marks) => {
  for (const name of ['src', 'srcdoc'] as const) {
    const original = Object.getOwnPropertyDescriptor(HTMLIFrameElement.prototype, name)
    Object.defineProperty(HTMLIFrameElement.prototype, name, {
      configurable: true,
      get(this: HTMLIFrameElement) {
        return original?.get?.call(this) ?? ''
      },
      set(this: HTMLIFrameElement, value: string) {
        blockFrame(this, String(value), marks)
      },
    })
  }
}

const shimImages = (replay: Replay, marks: Marks) => {
  const imageUrl = (value: string) => {
    if (!value || value.startsWith('data:') || value.startsWith('blob:')) return value
    const url = sameHostPath(value)
    return (url && replay.dataUrl(url.pathname + url.search)) ?? MISSING_IMAGE
  }
  const imageAttribute = (element: Element, name: string) =>
    (element instanceof HTMLImageElement && (name === 'src' || name === 'srcset')) ||
    (element instanceof HTMLSourceElement && name === 'srcset') ||
    (element instanceof SVGImageElement && (name === 'href' || name === 'xlink:href'))
  const setAttribute = Element.prototype.setAttribute
  Element.prototype.setAttribute = function setReplayedAttribute(name: string, value: string) {
    const lower = name.toLowerCase()
    if (frameAttribute(this, lower) && this instanceof HTMLIFrameElement)
      return blockFrame(this, String(value), marks)
    if (!imageAttribute(this, lower)) return setAttribute.call(this, name, value)
    if (lower === 'srcset') return setAttribute.call(this, name, '')
    return setAttribute.call(this, name, imageUrl(String(value)))
  }
  const src = Object.getOwnPropertyDescriptor(HTMLImageElement.prototype, 'src')
  Object.defineProperty(HTMLImageElement.prototype, 'src', {
    configurable: true,
    get(this: HTMLImageElement) {
      return src?.get?.call(this) ?? ''
    },
    set(this: HTMLImageElement, value: string) {
      src?.set?.call(this, imageUrl(String(value)))
    },
  })
  Object.defineProperty(HTMLImageElement.prototype, 'srcset', {
    configurable: true,
    get: () => '',
    set: () => {},
  })
}

const LEAVE_LOOP_MS = 1500

const stayInPlace = (recording: Recording, marks: Marks) => {
  let last = { href: '', at: 0 }
  window.agnesPrototypeLeave = (target) => {
    const value = String(target)
    const url = sameHostPath(value)
    if (!url) {
      window.open(value, '_blank', 'noopener')
      return
    }
    const asked = url.pathname + url.search
    const href = recording.redirects[asked] ?? recording.redirects[url.pathname] ?? asked + url.hash
    const now = Date.now()
    if (href === last.href && now - last.at < LEAVE_LOOP_MS) {
      marks.add('not-recorded', 'this page is not part of the prototype', {
        detail: url.pathname,
      })
      return
    }
    last = { href, at: now }
    window.agnesPrototype?.navigate?.(href)
  }
  window.agnesPrototypeReload = () => {
    marks.add('simulated', 'reloading is off in the prototype; the screen stays as it is')
  }
}

const SUCCESS_HOLD_MS = 600
const SIMULATED_RECENTLY_MS = 3000

const holdSuccess = (replay: Replay, marks: Marks) => {
  window.agnesPrototypeSuccess = (text, show, undo) => {
    let dismiss: (() => void) | null = null
    let cancelled = false
    if (undo) {
      marks.add(
        'simulated',
        `the app would confirm "${text}", but nothing is saved in the prototype`,
      )
      return () => undefined
    }
    window.setTimeout(() => {
      if (cancelled) return
      if (!replay.simulatedWithin(SIMULATED_RECENTLY_MS)) {
        dismiss = show()
        return
      }
      marks.add('simulated', `the app would confirm "${text}", but nothing was saved`)
    }, SUCCESS_HOLD_MS)
    return () => {
      cancelled = true
      dismiss?.()
    }
  }
}

const install = () => {
  const recording = readRecording()
  const stage = createStage()
  const marks = createMarks(recording, stage)
  const replay = createReplay(recording, marks)
  holdSuccess(replay, marks)
  explainLockedComposers(() => window.agnesPrototypeBody?.() ?? document.body)
  window.agnesPrototype = { start: recording.start }
  shimStorage()
  shimFetch(replay)
  shimXhr(replay)
  shimStreams(marks)
  shimImages(replay, marks)
  shimFrames(marks)
  stayInPlace(recording, marks)
  marks.mount()
}

install()
