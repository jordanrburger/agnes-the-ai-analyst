import { afterEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { editorApi } from './api'

const row = { id: 'p1', artifact_id: 'a1', title: 'Page', position: 0, source_type: 'markdown' }

afterEach(() => vi.unstubAllGlobals())

describe('reading the page list', () => {
  it('retries without trashed pages when the viewer cannot see them', async () => {
    const queries: string[] = []
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = new Request(input, init)
      const url = new URL(req.url)
      queries.push(url.searchParams.get('include_trashed') ?? '')
      if (url.searchParams.get('include_trashed') === 'true') {
        return new Response(JSON.stringify({ error: 'insufficient_level', message: 'No' }), {
          status: 403,
          headers: { 'Content-Type': 'application/json' },
        })
      }
      return new Response(JSON.stringify({ data: [row] }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    })
    const api = editorApi(createApiClient('csrf', 'http://localhost'))
    const result = await api.pages('a1')
    expect(queries).toEqual(['true', 'false'])
    expect(result.withTrashed).toBe(false)
    expect(result.rows).toHaveLength(1)
  })
})
