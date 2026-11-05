import { describe, expect, it } from 'vitest'
import { humanError } from './errorMessages'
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

describe('humanError', () => {
  const api = (status: number, detail: unknown) =>
    new ApiError(typeof detail === 'string' ? detail : JSON.stringify(detail), status, [], detail)

  it.each([
    [api(409, 'slug_exists'), 'An app with this slug already exists. Pick another slug.'],
    [api(409, 'deploy_empty_repo'), /no code yet/],
    [api(400, 'linked_app_not_hosted: this app runs outside Agnes'), /runs outside Agnes/],
    [api(400, 'idle_timeout_s must be between 60 and 172800'), /between 1 minute and 48 hours/],
    [api(422, 'reserved_env_name'), /AGNES_/],
    [api(422, { error: 'reserved_env_name', name: 'HTTP_PROXY' }), /That name is reserved/],
    [
      api(422, { error: 'invalid_name', max_length: 100, message: 'Use 1 to 100 characters.' }),
      'Use 1 to 100 characters.',
    ],
    [
      api(422, { error: 'invalid_description', max_length: 500 }),
      'Keep the description to 500 characters or fewer.',
    ],
    [api(422, { error: 'invalid_sleep_mode', valid: ['recreate', 'pause'] }), /recreate, pause/],
    [api(422, { error: 'invalid_deploy_mode', valid: ['prod', 'dev'] }), /prod, dev/],
    [api(400, { error: 'invalid_sha' }), /commit id/],
    [
      api(422, { error: 'invalid_data_package_ids', unknown: ['x1'], duplicates: ['d1'] }),
      /x1.*d1/,
    ],
    [api(422, { error: 'env_unset_conflict', names: ['API_URL'] }), /API_URL/],
    [api(409, { error: 'idempotency_key_conflict' }), /Use a new key/],
    [
      api(503, { error: 'data_app_files_unavailable', reason: 'object_store_not_configured' }),
      /Server config, Data apps/,
    ],
    [
      api(503, { error: 'data_app_files_unavailable', reason: 'gcs_unavailable' }),
      /Google Cloud Storage.*service account/,
    ],
    [
      api(503, { error: 'data_app_files_unavailable', reason: 'local_root_invalid' }),
      /folder for app files is not usable/,
    ],
    [api(413, { error: 'file_too_large', max_bytes: 10485760 }), /10 MB/],
    [api(501, { error: 'requires_postgres_backend' }), /Postgres/],
    [new ApiError('{"error":"empty_file"}', 422), /empty/],
    [api(500, 'some_unmapped_code'), /Reload the page/],
    [api(404, 'some_unmapped_code'), /no longer exists/],
    [new TypeError('Failed to fetch'), /Could not reach the server/],
  ])('turns %s into a plain sentence', (error, expected) => {
    const text = humanError(error)
    expect(text).not.toMatch(/[a-z]+_[a-z_]+/)
    if (typeof expected === 'string') expect(text).toBe(expected)
    else expect(text).toMatch(expected)
  })

  it('passes the server hint through unchanged when the refusal carries no coded message', () => {
    const hint = 'server-provided hint'
    const refusal = api(403, { reason: 'collection_edit_required', hint })
    expect(humanError(refusal)).toBe(hint)
  })
})
