import { describe, expect, it } from 'vitest'
import {
  arrivalVersion,
  hasArrival,
  readArrival,
  stayOnReader,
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
    })
    expect(readArrival({ search: '', hash: '#rv-thread-th_9a' })).toMatchObject({
      comments: true,
      thread: 'th_9a',
    })
    expect(readArrival({ search: '', hash: '#present=1' }).present).toBe(true)
  })

  it('ignores malformed values', () => {
    const a = readArrival({ search: '?version=-1&comments=yes', hash: '#rv-thread-<x>' })
    expect(a).toEqual({ version: null, comments: false, thread: null, present: false })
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
  it('opens an older version only when it exists below the head', () => {
    expect(arrivalVersion(2, 4)).toBe(2)
    expect(arrivalVersion(4, 4)).toBeNull()
    expect(arrivalVersion(7, 4)).toBeNull()
    expect(arrivalVersion(2, null)).toBeNull()
  })
})

describe('stayOnReader', () => {
  it('adds the flag that keeps a person on the reader host', () => {
    expect(stayOnReader('https://r.example.com/p/s1')).toBe('https://r.example.com/p/s1?reader=1')
    expect(stayOnReader('https://r.example.com/p/s1/review?v=2#x')).toBe(
      'https://r.example.com/p/s1/review?v=2&reader=1#x',
    )
  })
})
