import { afterEach, describe, expect, it, vi } from 'vitest'
import { sessionFetch, watchSessionExpiry } from './sessionExpiry'

function answer(status: number, url: string) {
  const response = new Response(null, { status })
  Object.defineProperty(response, 'url', { value: url })
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => response),
  )
}

afterEach(() => vi.unstubAllGlobals())

describe('sessionFetch', () => {
  it('sends a same-origin 401 to sign-in once, with the page to come back to', async () => {
    const leave = vi.fn()
    watchSessionExpiry(leave)
    window.history.replaceState(null, '', '/catalog/t/x?tab=a')
    answer(401, `${window.location.origin}/api/v2/sample/x`)
    await sessionFetch('/api/v2/sample/x')
    await sessionFetch('/api/v2/sample/x')
    expect(leave.mock.calls).toEqual([['/login?next=%2Fcatalog%2Ft%2Fx%3Ftab%3Da']])
  })

  it.each([
    ['another origin', 401, 'https://elsewhere.example/x', {}],
    ['its own credential', 401, '/api/x', { Authorization: 'Bearer t' }],
    ['a refusal', 403, '/api/x', {}],
  ])('leaves %s alone', async (_name, status, url, headers) => {
    const leave = vi.fn()
    watchSessionExpiry(leave)
    answer(status, new URL(url, window.location.origin).href)
    await sessionFetch('/api/x', { headers })
    expect(leave).not.toHaveBeenCalled()
  })
})
