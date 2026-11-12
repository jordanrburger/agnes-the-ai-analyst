import { describe, expect, it } from 'vitest'
import { intentKey, intentOf, parseVersion } from './discussLink'

describe('intentOf', () => {
  it('reads an artifact link with its ask, version and comment', () => {
    expect(intentOf({ artifact: 'a1', ask: '1', v: '3', comment: 't9' })).toEqual({
      kind: 'artifact',
      artifact: 'a1',
      ask: true,
      version: 3,
      comment: 't9',
    })
  })

  it('reads an action preview link and refuses it mixed with another conversation', () => {
    expect(intentOf({ action_preview: 'p', artifact: 'a', action: 'x' })).toEqual({
      kind: 'action',
      artifact: 'a',
      action: 'x',
      preview: 'p',
    })
    expect(intentOf({ action_preview: 'p', artifact: 'a', action: 'x', q: 'hi' })).toEqual({
      kind: 'conflict',
    })
    expect(intentOf({ action_preview: 'p', artifact: 'a' })).toEqual({ kind: 'conflict' })
  })

  it('reads a data app link unless a session, artifact or action preview wins', () => {
    expect(intentOf({ data_app: 'sales' })).toEqual({ kind: 'data_app', slug: 'sales' })
    expect(intentOf({ data_app: 'sales', session: 's1' })).toEqual({ kind: 'none' })
    expect(intentOf({ data_app: 'sales', artifact: 'a1' }).kind).toBe('artifact')
  })

  it('leaves an open conversation alone', () => {
    expect(intentOf({ artifact: 'a1', session: 's1' })).toEqual({ kind: 'none' })
  })

  it('accepts only a positive integer version', () => {
    expect(parseVersion('0')).toBeNull()
    expect(parseVersion('2147483648')).toBeNull()
    expect(parseVersion('12')).toBe(12)
  })
})

describe('intentKey', () => {
  it('differs per link and is null without one', () => {
    const a = intentKey(intentOf({ artifact: 'a' }))
    expect(a).not.toBeNull()
    expect(intentKey(intentOf({ artifact: 'a' }))).toBe(a)
    expect(intentKey(intentOf({ artifact: 'b' }))).not.toBe(a)
    expect(intentKey(intentOf({ artifact: 'a', ask: '1' }))).not.toBe(a)
    expect(intentKey(intentOf({ data_app: 'x' }))).not.toBe(intentKey(intentOf({ data_app: 'y' })))
    expect(intentKey(intentOf({}))).toBeNull()
  })
})
