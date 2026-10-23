import { describe, expect, it } from 'vitest'
import { refusalCopy, targetFrom } from './artifactTarget'

describe('targetFrom', () => {
  it('takes the share id from a reader url and strips the trailing slash', () => {
    expect(
      targetFrom(
        { url: 'https://r.example/p/abc/', version: 2, title: ' T ' },
        'https://r.example',
      ),
    ).toEqual({
      ref: 'abc',
      version: 2,
      title: 'T',
      url: 'https://r.example/p/abc',
    })
  })

  it('refuses any url that is not on the configured reader origin', () => {
    const item = { url: 'http://reader.test/p/abc', version: 1 }
    expect(targetFrom(item, '')).toBeNull()
    expect(
      targetFrom({ url: 'https://evil.example/p/abc', version: 1 }, 'http://reader.test'),
    ).toBeNull()
    expect(targetFrom(item, 'http://reader.test')?.ref).toBe('abc')
  })

  it('needs a version', () => {
    expect(targetFrom({ url: 'https://r.example/p/abc', version: null }, '')).toBeNull()
  })
})

describe('refusalCopy', () => {
  it('names the reason and falls back for an unknown one', () => {
    expect(refusalCopy('artifact_not_found', 'Q3')).toContain('you no longer have access')
    expect(refusalCopy('whatever', '')).toContain('it can no longer continue')
  })
})
