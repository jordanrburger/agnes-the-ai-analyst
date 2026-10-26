import { describe, expect, it } from 'vitest'
import { fixesConnection, plainError } from './errors'

describe('plainError', () => {
  it('names a known engine code and keeps the raw text', () => {
    const raw = 'engine turn failed: 503: kai_integration_not_configured'
    expect(plainError(raw)).toEqual({
      text: "The AI service isn't set up on this workspace.",
      cause: 'ai_setup',
      raw,
    })
    expect(plainError(null, 'wait_exhausted')?.cause).toBe('limit')
  })

  it('reads the HTTP status class', () => {
    expect(plainError('engine turn failed: 503: upstream_down')).toMatchObject({
      text: "The AI service didn't answer. Trying again usually helps.",
      cause: 'unavailable',
    })
    expect(plainError('tool call failed: 503: Service Unavailable')?.cause).toBe('unavailable')
    expect(plainError('engine turn failed: 401: bad_token')?.cause).toBe('auth')
    expect(plainError('keboola call failed: 403: forbidden')).toMatchObject({
      text: 'A service it uses refused its access. A connection or key may need to be set up again.',
      cause: 'auth',
    })
    expect(plainError('engine turn failed: 400: invalid_request')).toMatchObject({
      text: 'The AI service turned down its request.',
      cause: 'rejected',
    })
  })

  it('keeps a sentence a person wrote, and hides machine text it cannot read', () => {
    expect(plainError('The ledger table was not reachable.')).toMatchObject({
      text: 'The ledger table was not reachable.',
      cause: 'connection',
    })
    expect(plainError('engine_error')).toMatchObject({
      text: 'Something went wrong while it ran. Trying again usually helps.',
      cause: 'other',
      raw: 'engine_error',
    })
    expect(plainError('ECONNREFUSED: connect failed')?.cause).toBe('connection')
    expect(plainError('Checked 500 rows and stopped.')?.cause).toBe('other')
    expect(plainError('ValueError: invalid literal for int()')).toMatchObject({
      text: 'Something went wrong while it ran. Trying again usually helps.',
      cause: 'other',
      raw: 'ValueError: invalid literal for int()',
    })
    expect(plainError('')).toBeNull()
  })

  it('offers a connection fix only for a connection cause', () => {
    expect(fixesConnection(plainError('engine turn failed: 401: bad_token'))).toBe(true)
    expect(fixesConnection(plainError('could not reach host: ENOTFOUND'))).toBe(true)
    expect(
      fixesConnection(plainError('engine turn failed: 503: kai_integration_not_configured')),
    ).toBe(false)
    expect(fixesConnection(null)).toBe(true)
    expect(fixesConnection(plainError('That step is not allowed by policy.'))).toBe(false)
    expect(fixesConnection(plainError('Your session has expired, start a new chat.'))).toBe(false)
    expect(fixesConnection(plainError('Unauthorized: invalid token'))).toBe(true)
  })

  it('keeps the explanation after a status prefix', () => {
    const e = plainError('notion: 401 Unauthorized. No Notion sign-in for this user.')
    expect(e?.text).toBe('No Notion sign-in for you.')
    expect(plainError("Missing this user's Notion token.")?.text).toBe('Missing your Notion token.')
    expect(e?.cause).toBe('auth')
  })
})
