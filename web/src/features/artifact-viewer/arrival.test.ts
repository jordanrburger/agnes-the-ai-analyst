import { describe, expect, it } from 'vitest'
import {
  arrivalVersion,
  documentHash,
  hasArrival,
  linkLanguage,
  withLanguage,
  passageLink,
  readArrival,
  reviewHref,
  utmTags,
  withVersion,
  withoutArrival,
} from './arrival'

describe('readArrival', () => {
  it('reads a forwarded version, comments flag, thread and present link', () => {
    expect(readArrival({ search: '?version=2&comments=1', hash: '' })).toEqual({
      version: 2,
      comments: true,
      thread: null,
      present: false,
      slide: null,
    })
    expect(readArrival({ search: '', hash: '#rv-thread-th_9a' })).toMatchObject({
      comments: true,
      thread: 'th_9a',
    })
    expect(readArrival({ search: '', hash: '#present=1' }).present).toBe(true)
    expect(readArrival({ search: '', hash: '#present=7' })).toMatchObject({
      present: true,
      slide: 7,
    })
    expect(readArrival({ search: '', hash: '#present=0' }).present).toBe(false)
  })

  it('ignores malformed values', () => {
    const a = readArrival({ search: '?version=-1&comments=yes', hash: '#rv-thread-<x>' })
    expect(a).toEqual({
      version: null,
      comments: false,
      thread: null,
      present: false,
      slide: null,
    })
    expect(hasArrival(a)).toBe(false)
  })
})

describe('withoutArrival', () => {
  it('drops only the arrival parts of the address', () => {
    expect(
      withoutArrival({
        pathname: '/artifacts/a1',
        search: '?version=2&comments=1&space=s1',
        hash: '#rv-thread-t1',
      }),
    ).toBe('/artifacts/a1?version=2&space=s1')
    expect(withoutArrival({ pathname: '/artifacts/a1', search: '', hash: '#pd-watch' })).toBe(
      '/artifacts/a1#pd-watch',
    )
  })
})

describe('withVersion', () => {
  it('keeps an older version in the address and drops it for the latest', () => {
    const at = { pathname: '/artifacts/a1', search: '?space=s1', hash: '#pd-watch' }
    expect(withVersion(at, 2)).toBe('/artifacts/a1?space=s1&version=2#pd-watch')
    expect(withVersion({ ...at, search: '?version=2' }, null)).toBe('/artifacts/a1#pd-watch')
  })
})

describe('arrivalVersion', () => {
  it('opens an asked version that exists, including one after the default', () => {
    expect(arrivalVersion(2, 4, [4, 3, 2, 1])).toBe(2)
    expect(arrivalVersion(2, 1, [2, 1])).toBe(2)
    expect(arrivalVersion(4, 4, [4, 3])).toBeNull()
    expect(arrivalVersion(7, 4, [4, 3])).toBeNull()
    expect(arrivalVersion(2, null, [2])).toBeNull()
  })
})

describe('reviewHref', () => {
  it('links the review address so a member lands in the viewer', () => {
    expect(reviewHref('https://r.example.com/p/s1/review', 2)).toBe(
      'https://r.example.com/p/s1/review?v=2',
    )
    expect(reviewHref('https://r.example.com/p/s1/review')).toBe(
      'https://r.example.com/p/s1/review',
    )
  })
})

describe('documentHash', () => {
  it('passes a section link to the document and keeps the viewer’s own anchors', () => {
    expect(documentHash('#q3-totals')).toBe('#q3-totals')
    expect(documentHash('')).toBe('')
    for (const own of ['#rv-thread-t1', '#present', '#present=1', '#pd-watch', '#lifecycle'])
      expect(documentHash(own)).toBe('')
    expect(documentHash('#a"><script>')).toBe('')
  })

  it('passes a passage link to the document and rejects a malformed or oversized one', () => {
    const spec = JSON.stringify({ exact: 'Costs fell.', prefix: '', suffix: '' })
    const passage = `agnes-passage=${encodeURIComponent(spec)}`
    expect(documentHash(`#${passage}`)).toBe(`#${passage}`)
    expect(documentHash(`#tab=2&${passage}`)).toBe(`#tab=2&${passage}`)
    expect(documentHash('#agnes-passage=')).toBe('')
    expect(documentHash('#agnes-passage={"exact":"x"}')).toBe('')
    expect(documentHash('#agnes-passage=%22x%22<script>')).toBe('')
    expect(documentHash(`#x"><b>&${passage}`)).toBe('')
    expect(documentHash(`#${'a'.repeat(600)}&${passage}`)).toBe('')
    expect(documentHash(`#agnes-passage=${'a'.repeat(4101)}`)).toBe('')
  })
})

describe('passageLink', () => {
  const spec = JSON.stringify({ exact: 'Costs fell.', prefix: '', suffix: '' })
  const fragment = `#tab=2&agnes-passage=${encodeURIComponent(spec)}`

  it('pins the link to the version or Page version on screen and keeps the passage', () => {
    expect(passageLink('https://reader.example/p/s1', 4, null, fragment)).toBe(
      `https://reader.example/p/s1/v/4${fragment}`,
    )
    expect(passageLink('https://reader.example/p/s1/', 2, 'ap_1', fragment)).toBe(
      `https://reader.example/p/s1/pages/ap_1/v/2${fragment}`,
    )
  })

  it('copies nothing for a forged or malformed request from the frame', () => {
    expect(passageLink('https://reader.example/p/s1', 4, null, '#totals')).toBeNull()
    expect(passageLink('https://reader.example/p/s1', 4, null, 42)).toBeNull()
    expect(passageLink('https://reader.example/p/s1', 4, null, '#agnes-passage=<x>')).toBeNull()
    expect(passageLink('https://reader.example/p/s1', null, null, fragment)).toBeNull()
    expect(passageLink('https://reader.example/p/s1', 4, '../x', fragment)).toBeNull()
    expect(passageLink(null, 4, null, fragment)).toBeNull()
  })
})

describe('utmTags', () => {
  it('keeps the five campaign tags the server accepts, in their order, and drops bad values', () => {
    expect(
      utmTags('?utm_campaign=q3&x=1&utm_source=mail&utm_medium=%01&utm_term=' + 'a'.repeat(101)),
    ).toEqual([
      ['utm_source', 'mail'],
      ['utm_campaign', 'q3'],
    ])
    expect(utmTags('?utm_source=a&utm_source=b')).toEqual([['utm_source', 'a']])
    expect(utmTags('')).toEqual([])
  })
})

describe('linkLanguage', () => {
  it('takes one valid language tag from the link', () => {
    expect(linkLanguage('?lang=en')).toBe('en')
    expect(linkLanguage('?version=2&lang=pt-BR&utm_source=mail')).toBe('pt-BR')
    expect(linkLanguage('?lang=zh-Hant-TW')).toBe('zh-Hant-TW')
  })

  it('ignores a missing, repeated or malformed language', () => {
    expect(linkLanguage('')).toBeNull()
    expect(linkLanguage('?lang=')).toBeNull()
    expect(linkLanguage('?lang=en&lang=cs')).toBeNull()
    expect(linkLanguage('?lang=e')).toBeNull()
    expect(linkLanguage('?lang=en_US')).toBeNull()
    expect(linkLanguage('?lang=en%22%3E%3Cscript%3E')).toBeNull()
    expect(linkLanguage('?lang=1en')).toBeNull()
    expect(linkLanguage('?lang=en-a-b-c-d')).toBeNull()
    expect(linkLanguage('?lang=abcdefghi')).toBeNull()
  })
})

describe('withLanguage', () => {
  it('adds a valid language to the reader link the password prompt opens', () => {
    expect(withLanguage('https://reader.example/p/abc', 'en')).toBe(
      'https://reader.example/p/abc?lang=en',
    )
    expect(withLanguage('https://reader.example/p/abc/pages/x?v=2', 'cs')).toBe(
      'https://reader.example/p/abc/pages/x?v=2&lang=cs',
    )
  })

  it('leaves the link alone without a valid language', () => {
    expect(withLanguage('https://reader.example/p/abc', null)).toBe('https://reader.example/p/abc')
    expect(withLanguage('https://reader.example/p/abc', '<x>')).toBe('https://reader.example/p/abc')
  })
})
