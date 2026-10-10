import { describe, expect, it } from 'vitest'
import { ApiError, errorDetail, fieldErrors, unwrap } from './errors'

describe('unwrap', () => {
  it('resolves the data on success', async () => {
    const response = new Response(null, { status: 200 })
    await expect(unwrap(Promise.resolve({ data: { ok: true }, response }))).resolves.toEqual({
      ok: true,
    })
  })

  it('throws an ApiError carrying the status and the server detail', async () => {
    const response = new Response(null, { status: 404 })
    await expect(
      unwrap(Promise.resolve({ error: { detail: 'Package not found' }, response })),
    ).rejects.toMatchObject({ message: 'Package not found', status: 404 })
  })

  it('throws an ApiError for a non-ok response with no error body', async () => {
    const response = new Response(null, { status: 500 })
    await expect(unwrap(Promise.resolve({ response }))).rejects.toMatchObject({
      message: 'HTTP 500',
      status: 500,
    })
  })

  it('keeps a structured server detail on the error rather than only its JSON text', async () => {
    const response = new Response(null, { status: 502 })
    const detail = { error: 'oauth_discovery_failed', token_endpoint: 'https://as.example/token' }
    await expect(unwrap(Promise.resolve({ error: { detail }, response }))).rejects.toMatchObject({
      status: 502,
      detail,
    })
  })

  it('rejects with an actual ApiError instance', async () => {
    const response = new Response(null, { status: 404 })
    await expect(
      unwrap(Promise.resolve({ error: { detail: 'nope' }, response })),
    ).rejects.toBeInstanceOf(ApiError)
  })
})

describe('errorDetail', () => {
  it('prefers the server detail string', () => {
    expect(errorDetail({ detail: 'bad' })).toBe('bad')
  })
  it('stringifies a non-string detail', () => {
    expect(errorDetail({ detail: { field: 'x' } })).toBe('{"field":"x"}')
  })
  it('falls back to the HTTP status', () => {
    expect(errorDetail(undefined, new Response(null, { status: 500 }))).toBe('HTTP 500')
  })
  it('falls back to the error message', () => {
    expect(errorDetail(new Error('boom'))).toBe('boom')
  })
})

describe('fieldErrors', () => {
  it('maps a FastAPI validation list onto the last segment of each loc', () => {
    expect(
      fieldErrors({
        detail: [
          { loc: ['body', 'name'], msg: 'Field required', type: 'missing' },
          { loc: ['body', 'limits', 'max_rows'], msg: 'Too large', type: 'value_error' },
        ],
      }),
    ).toEqual([
      { field: 'name', message: 'Field required' },
      { field: 'max_rows', message: 'Too large' },
    ])
  })

  it('skips entries whose loc ends in an index or that carry no message', () => {
    expect(
      fieldErrors({ detail: [{ loc: ['body', 0], msg: 'bad' }, { loc: ['body', 'x'] }, 'junk'] }),
    ).toEqual([])
  })

  it('returns nothing for a string detail or no detail', () => {
    expect(fieldErrors({ detail: 'Forbidden' })).toEqual([])
    expect(fieldErrors(undefined)).toEqual([])
  })

  it('rides on the ApiError unwrap throws', async () => {
    const response = new Response(null, { status: 422 })
    await expect(
      unwrap(
        Promise.resolve({
          error: { detail: [{ loc: ['body', 'name'], msg: 'Required' }] },
          response,
        }),
      ),
    ).rejects.toMatchObject({ status: 422, fieldErrors: [{ field: 'name', message: 'Required' }] })
  })
})
