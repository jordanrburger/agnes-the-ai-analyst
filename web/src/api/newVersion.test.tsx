import { describe, expect, it, vi } from 'vitest'
import { VERSION_HEADER, noticeVersion, watchNewVersion } from './newVersion'

const served = (version: string | null, url = `${window.location.origin}/api/me`) => {
  const response = new Response(null, {
    headers: version === null ? {} : { [VERSION_HEADER]: version },
  })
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
    ['no header', served(null)],
    ['another origin', served('2.0', 'https://elsewhere.example/api/me')],
  ])('stays quiet for %s', (_name, response) => {
    const announce = vi.fn()
    watchNewVersion('1.0', announce)
    noticeVersion(response)
    expect(announce).not.toHaveBeenCalled()
  })
})
