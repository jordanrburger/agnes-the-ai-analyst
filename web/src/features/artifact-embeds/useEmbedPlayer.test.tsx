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
    hook.result.current.frameRef('a', 'src-1')(frame)
  })
  return { hook, frame, source: frame.contentWindow as Window }
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date('2026-11-10T10:00:00Z'))
  activation(true)
})

afterEach(() => {
  vi.useRealTimers()
  document.body.innerHTML = ''
  activation(undefined)
})

describe('useEmbedPlayer', () => {
  it('opens and mounts the player at once when the reader just interacted', () => {
    const { hook, source } = setup()
    post(source, request())
    expect(hook.result.current.state?.request.provider).toBe('youtube')
    expect(hook.result.current.state?.staged).toBe(false)
  })

  it('opens staged, with no player yet, when there was no recent interaction', () => {
    activation(false)
    const { hook, source } = setup()
    post(source, request())
    expect(hook.result.current.state?.staged).toBe(true)
    act(() => hook.result.current.play())
    expect(hook.result.current.state?.staged).toBe(false)
  })

  it('opens staged when the activation API is missing', () => {
    activation(undefined)
    const { hook, source } = setup()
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

  it('ignores a frame that left the document', () => {
    const { hook, frame, source } = setup()
    frame.remove()
    post(source, request())
    expect(hook.result.current.state).toBeNull()
  })

  it('forgets a dismissal when the frame is loaded from another source', () => {
    const { hook, frame, source } = setup()
    post(source, request())
    act(() => hook.result.current.close())
    vi.setSystemTime(Date.now() + 5000)
    activation(false)
    post(source, request())
    expect(hook.result.current.state).toBeNull()
    act(() => {
      hook.result.current.frameRef('a', 'src-2')(frame)
    })
    post(source, request())
    expect(hook.result.current.state?.staged).toBe(true)
  })

  it('rejects the Google provider', () => {
    const { hook, source } = setup()
    post(source, request({ provider: 'google_sheets', fields: { id: '1'.repeat(44) } }))
    post(source, request({ provider: 'google_docs', fields: { id: '1'.repeat(44) } }))
    expect(hook.result.current.state).toBeNull()
  })

  it('rejects an oversized title, extra fields and a malformed field', () => {
    const { hook, source } = setup()
    post(source, request({ title: 'x'.repeat(201) }))
    post(source, request({ fields: { id: YT, extra: 'a' } }))
    post(source, request({ fields: { id: 'nope' } }))
    post(source, request({ v: 2 }))
    post(source, request({ type: 'other' }))
    post(source, 'agnes:embed-play')
    post(source, [request()])
    expect(hook.result.current.state).toBeNull()
  })

  it('shows one player at a time and ignores further requests while it is open', () => {
    const { hook, source } = setup()
    post(source, request())
    vi.setSystemTime(Date.now() + 5000)
    post(source, request({ provider: 'loom', fields: { id: '0123456789abcdef'.repeat(2) } }))
    expect(hook.result.current.state?.request.provider).toBe('youtube')
  })

  it('ignores a frame that asks again without interaction after the reader dismissed the player', () => {
    const { hook, source } = setup()
    post(source, request())
    act(() => hook.result.current.close())
    expect(hook.result.current.state).toBeNull()
    vi.setSystemTime(Date.now() + 5000)
    activation(false)
    post(source, request())
    expect(hook.result.current.state).toBeNull()
    vi.setSystemTime(Date.now() + 5000)
    activation(true)
    post(source, request())
    expect(hook.result.current.state).not.toBeNull()
  })

  it('accepts at most one request per second from a frame', () => {
    const { hook, source } = setup()
    post(source, request({ fields: { id: 'aaaaaaaaaaa' } }))
    act(() => hook.result.current.close())
    activation(true)
    vi.setSystemTime(Date.now() + 200)
    post(source, request())
    expect(hook.result.current.state).toBeNull()
    vi.setSystemTime(Date.now() + 1500)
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
