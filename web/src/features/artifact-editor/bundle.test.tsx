import { afterEach, describe, expect, it, vi } from 'vitest'
import { bundleChanged, bundleFromHtml, loadedBundle, servedBundle } from './bundle'

const shell = (entry: string, island = true) =>
  `<!doctype html><html><head>
<link rel="stylesheet" href="/static/spa/assets/main-abc.css">
<script type="application/json" id="bootstrap">{"a":1}</script>
<script type="module" src="${entry}"></script>
${island ? '<script type="module" src="/static/spa/assets/ask-anywhere-9f.js"></script>' : ''}
</head><body><div id="agnes-spa"></div></body></html>`

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('the bundle the page runs', () => {
  it('is the main entry script of the real shell, whatever else the shell loads', () => {
    expect(bundleFromHtml(shell('/static/spa/assets/main-AAA.js'))).toBe(
      '/static/spa/assets/main-AAA.js',
    )
    expect(bundleFromHtml(shell('/static/spa/assets/main-AAA.js', false))).toBe(
      bundleFromHtml(shell('/static/spa/assets/main-AAA.js', true)),
    )
  })

  it('reads the loaded page the same way', () => {
    const doc = new DOMParser().parseFromString(
      shell('/static/spa/assets/main-AAA.js'),
      'text/html',
    )
    expect(loadedBundle(doc)).toBe('/static/spa/assets/main-AAA.js')
  })

  it('is empty when there is no built entry, as with a dev server or a login page', () => {
    expect(bundleFromHtml('<html><body>Sign in</body></html>')).toBe('')
  })

  it('shows a change only when both are known and differ', () => {
    const before = bundleFromHtml(shell('/static/spa/assets/main-AAA.js'))
    const after = bundleFromHtml(shell('/static/spa/assets/main-BBB.js'))
    expect(bundleChanged(before, before)).toBe(false)
    expect(bundleChanged(before, after)).toBe(true)
    expect(bundleChanged('', after)).toBe(false)
    expect(bundleChanged(before, '')).toBe(false)
  })
})

describe('asking the server for the current shell', () => {
  it('does not follow a redirect and reports it as unknown', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      status: 0,
      type: 'opaqueredirect',
      redirected: false,
      text: async () => shell('/static/spa/assets/main-LOGIN.js'),
    })
    vi.stubGlobal('fetch', fetchMock)
    expect(await servedBundle()).toBe('')
    expect(fetchMock.mock.calls[0]?.[1]).toMatchObject({ redirect: 'manual' })
  })

  it('reports a server error or a network failure as worth trying again', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValueOnce({ status: 503, type: 'basic', redirected: false }),
    )
    expect(await servedBundle()).toBeNull()
    vi.stubGlobal('fetch', vi.fn().mockRejectedValueOnce(new TypeError('network')))
    expect(await servedBundle()).toBeNull()
  })

  it('gives up on a shell that does not answer in time, and on an abort', async () => {
    vi.useFakeTimers()
    const hang = (_input: unknown, init?: RequestInit) =>
      new Promise<Response>((_, reject) => {
        init?.signal?.addEventListener('abort', () => reject(new DOMException('x', 'AbortError')))
      })
    vi.stubGlobal('fetch', vi.fn(hang))
    const slow = servedBundle(undefined, 15_000)
    await vi.advanceTimersByTimeAsync(15_001)
    expect(await slow).toBeNull()
    const controller = new AbortController()
    const aborted = servedBundle(controller.signal, 15_000)
    controller.abort()
    expect(await aborted).toBeNull()
    vi.useRealTimers()
  })

  it('treats a redirected or non-200 answer as unknown and a plain 200 as the shell', async () => {
    const answer = (status: number, redirected: boolean) => ({
      status,
      type: 'basic',
      redirected,
      text: async () => shell('/static/spa/assets/main-NEW.js'),
    })
    vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(answer(200, true)))
    expect(await servedBundle()).toBe('')
    vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(answer(403, false)))
    expect(await servedBundle()).toBe('')
    vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(answer(200, false)))
    expect(await servedBundle()).toBe('/static/spa/assets/main-NEW.js')
  })
})
