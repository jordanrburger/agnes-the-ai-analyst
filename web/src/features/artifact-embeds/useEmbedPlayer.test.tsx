import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useEmbedPlayer } from './useEmbedPlayer'

const READER = 'https://hub.example.com'
const YT = 'dQw4w9WgXcQ'

const request = (over: Record<string, unknown> = {}) => ({
  type: 'agnes:embed-play',
  v: 1,
  provider: 'youtube',
  fields: { id: YT },
  title: 'Demo',
  ...over,
})

const makeFrame = () => {
  const frame = document.createElement('iframe')
  document.body.appendChild(frame)
  return frame
}

const activation = (isActive: boolean | undefined) => {
  Object.defineProperty(navigator, 'userActivation', {
    configurable: true,
    value: isActive === undefined ? undefined : { isActive },
  })
}

const focusOn = (node: Element | null) => {
  Object.defineProperty(document, 'activeElement', { configurable: true, get: () => node })
}

const post = (source: Window | null, data: unknown) => {
  act(() => {
    window.dispatchEvent(new MessageEvent('message', { data, source }))
  })
}

const setup = (options: { enabled?: boolean; readerOrigin?: string } = {}) => {
  const hook = renderHook(() =>
    useEmbedPlayer({
      enabled: options.enabled ?? true,
      readerOrigin: options.readerOrigin ?? READER,
    }),
  )
  const frame = makeFrame()
  act(() => {
    hook.result.current.frameRef('a')(frame)
  })
  focusOn(frame)
  return { hook, frame, source: frame.contentWindow as Window }
}

const later = (ms = 5000) => vi.setSystemTime(Date.now() + ms)

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date('2026-11-10T10:00:00Z'))
  activation(true)
})

afterEach(() => {
  vi.useRealTimers()
  document.body.innerHTML = ''
  activation(undefined)
  Reflect.deleteProperty(document, 'activeElement')
})

describe('useEmbedPlayer', () => {
  it('mounts the player at once after a click inside the frame itself', () => {
    const { hook, source } = setup()
    post(source, request())
    expect(hook.result.current.state?.request.provider).toBe('youtube')
    expect(hook.result.current.state?.staged).toBe(false)
  })

  it('opens staged when the last click was elsewhere in the page, such as a chat input', () => {
    const { hook, source } = setup()
    const input = document.createElement('input')
    document.body.appendChild(input)
    focusOn(input)
    post(source, request())
    expect(hook.result.current.state?.staged).toBe(true)
  })

  it('opens staged when there was no recent interaction or no activation API', () => {
    const quiet = setup()
    activation(false)
    post(quiet.source, request())
    expect(quiet.hook.result.current.state?.staged).toBe(true)
    act(() => quiet.hook.result.current.play())
    expect(quiet.hook.result.current.state?.staged).toBe(false)
    document.body.innerHTML = ''
    const missing = setup()
    activation(undefined)
    post(missing.source, request())
    expect(missing.hook.result.current.state?.staged).toBe(true)
  })

  it('stages every later request from a frame whose player the reader dismissed', () => {
    const { hook, frame, source } = setup()
    post(source, request())
    act(() => hook.result.current.close())
    expect(hook.result.current.state).toBeNull()
    focusOn(frame)
    later()
    post(source, request())
    expect(hook.result.current.state?.staged).toBe(true)
  })

  it('stages a request that follows a click on the dialog Close button', () => {
    const { hook, source } = setup()
    post(source, request())
    const close = document.createElement('button')
    document.body.appendChild(close)
    focusOn(close)
    act(() => hook.result.current.close())
    later(1500)
    post(source, request())
    expect(hook.result.current.state?.staged).toBe(true)
  })

  it('trusts the frame again after its document reloads, even at the same address', () => {
    const { hook, frame, source } = setup()
    post(source, request())
    act(() => hook.result.current.close())
    act(() => {
      frame.dispatchEvent(new Event('load'))
    })
    focusOn(frame)
    later()
    post(source, request())
    expect(hook.result.current.state?.staged).toBe(false)
  })

  it('keeps the dismissal when only the address of the frame changes, until it loads', () => {
    const { hook, frame, source } = setup()
    post(source, request())
    act(() => hook.result.current.close())
    frame.setAttribute('src', 'https://hub.example.com/p/x#one')
    frame.setAttribute('src', 'https://hub.example.com/p/x#two')
    focusOn(frame)
    later()
    post(frame.contentWindow ?? source, request())
    expect(hook.result.current.state?.staged).toBe(true)
  })

  it('keeps the dismissal across a re-render that registers the same frame again', () => {
    const { hook, frame, source } = setup()
    post(source, request())
    act(() => hook.result.current.close())
    act(() => {
      const again = hook.result.current.frameRef('a')
      again(null)
      again(frame)
    })
    focusOn(frame)
    later()
    post(source, request())
    expect(hook.result.current.state?.staged).toBe(true)
  })

  it('ignores a message from a window that is not a registered frame', () => {
    const { hook } = setup()
    const stranger = makeFrame().contentWindow as Window
    post(stranger, request())
    post(window, request())
    post(null, request())
    expect(hook.result.current.state).toBeNull()
  })

  it('ignores a frame whose reference was cleared or that left the document', () => {
    const cleared = setup()
    const ref = cleared.hook.result.current.frameRef('a')
    act(() => {
      ref(cleared.frame)
      ref(null)
    })
    post(cleared.source, request())
    expect(cleared.hook.result.current.state).toBeNull()
    const gone = setup()
    gone.frame.remove()
    post(gone.source, request())
    expect(gone.hook.result.current.state).toBeNull()
  })

  it('stops listening when the component unmounts', () => {
    const { hook, source } = setup()
    hook.unmount()
    post(source, request())
    expect(hook.result.current.state).toBeNull()
  })

  it('rejects the Google provider', () => {
    const { hook, source } = setup()
    post(source, request({ provider: 'google_sheets', fields: { id: '1'.repeat(44) } }))
    post(source, request({ provider: 'google_docs', fields: { id: '1'.repeat(44) } }))
    expect(hook.result.current.state).toBeNull()
  })

  it('rejects an oversized title, extra fields, a malformed field and a trailing newline', () => {
    const { hook, source } = setup()
    post(source, request({ title: 'x'.repeat(201) }))
    post(source, request({ fields: { id: YT, extra: 'a' } }))
    post(source, request({ fields: { id: 'nope' } }))
    post(source, request({ fields: { id: `${YT}\n` } }))
    post(source, request({ v: 2 }))
    post(source, request({ type: 'other' }))
    post(source, 'agnes:embed-play')
    post(source, [request()])
    expect(hook.result.current.state).toBeNull()
  })

  it('shows one player at a time and ignores further requests while it is open', () => {
    const { hook, source } = setup()
    post(source, request())
    later()
    post(source, request({ provider: 'loom', fields: { id: '0123456789abcdef'.repeat(2) } }))
    expect(hook.result.current.state?.request.provider).toBe('youtube')
  })

  it('accepts at most one request per second from a frame', () => {
    const { hook, frame, source } = setup()
    post(source, request({ fields: { id: 'aaaaaaaaaaa' } }))
    act(() => hook.result.current.close())
    focusOn(frame)
    vi.setSystemTime(Date.now() + 200)
    post(source, request())
    expect(hook.result.current.state).toBeNull()
    later(1500)
    post(source, request())
    expect(hook.result.current.state?.request.fields.id).toBe(YT)
  })

  it('does nothing while the switch is off or without a trusted reader origin', () => {
    const off = setup({ enabled: false })
    post(off.source, request())
    expect(off.hook.result.current.state).toBeNull()
    const noOrigin = setup({ readerOrigin: '' })
    post(noOrigin.source, request())
    expect(noOrigin.hook.result.current.state).toBeNull()
  })

  it('builds the player address from the trusted origin, never from the message', () => {
    const { hook, source } = setup()
    post(source, { ...request(), origin: 'https://evil.example', src: 'https://evil.example/x' })
    expect(hook.result.current.state?.src).toBe(`${READER}/_embed/play?p=youtube&id=${YT}`)
  })

  it('returns focus to the frame on close', () => {
    const { hook, frame, source } = setup()
    post(source, request())
    const focus = vi.spyOn(frame, 'focus')
    act(() => hook.result.current.close())
    expect(focus).toHaveBeenCalled()
  })
})
