import { describe, expect, it } from 'vitest'
import { ApiError, errorDetail, unwrap } from './errors'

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
