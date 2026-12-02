import { describe, expect, it, vi } from 'vitest'
import { NOTICE_HEADER, VERSION_HEADER, noticeVersion, watchNewVersion } from './newVersion'
import { sessionFetch } from './sessionExpiry'

const served = (
  version: string | null,
  { notice = true, url = `${window.location.origin}/api/me` } = {},
) => {
  const headers: Record<string, string> = {}
  if (version !== null) headers[VERSION_HEADER] = version
  if (notice) headers[NOTICE_HEADER] = 'on'
  const response = new Response(null, { headers })
  Object.defineProperty(response, 'url', { value: url })
  return response
}

describe('noticeVersion', () => {
  it('announces once when the server reports a version other than the one the tab loaded', () => {
    const announce = vi.fn()
    watchNewVersion('1.0+2026.11.5', announce)
    noticeVersion(served('1.0+2026.11.5'))
    noticeVersion(served('1.0+2026.11.6'))
    noticeVersion(served('1.0+2026.11.7'))
    expect(announce).toHaveBeenCalledTimes(1)
  })

  it.each([
    ['no version header', served(null)],
    ['the switch off on the server', served('2.0', { notice: false })],
    ['another origin', served('2.0', { url: 'https://elsewhere.example/api/me' })],
  ])('stays quiet for %s', (_name, response) => {
    const announce = vi.fn()
    watchNewVersion('1.0', announce)
    noticeVersion(response)
    expect(announce).not.toHaveBeenCalled()
  })
})

describe('sessionFetch', () => {
  it('announces a new version from a plain fetch response', async () => {
    const announce = vi.fn()
    watchNewVersion('1.0', announce)
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(served('2.0')))
    await sessionFetch('/api/artifacts/a/sheet')
    vi.unstubAllGlobals()
    expect(announce).toHaveBeenCalledTimes(1)
  })
})
