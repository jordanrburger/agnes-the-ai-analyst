import { afterEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import {
  connectionReason,
  errorMessage,
  isPublicUrlMissing,
  mcpSourcesApi,
  oauthDiscoveryDetail,
  toDiscoveredTools,
} from './api'

afterEach(() => vi.unstubAllGlobals())

describe('create', () => {
  it('refuses a created source that came back without an id', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(
        async () =>
          new Response('{}', { status: 201, headers: { 'Content-Type': 'application/json' } }),
      ),
    )
    const sources = mcpSourcesApi(createApiClient('t', 'http://localhost'))
    await expect(
      sources.create({ name: 'fetch', url: 'https://mcp.example' } as never),
    ).rejects.toThrow('did not return its id')
  })
})

describe('connectionReason', () => {
  it.each([
    [
      "introspect_failed: HTTPStatusError: Client error '401 Unauthorized' for url 'https://x'",
      'the server rejected the credentials (401 Unauthorized)',
    ],
    ['Client error 403 Forbidden', 'the server refused access (403 Forbidden)'],
    ['404 Not Found', 'the server has nothing at that address (404 Not Found)'],
    ['introspect_failed: connection refused', 'connection refused'],
  ])('turns %s into plain words', (raw, expected) => {
    expect(connectionReason(raw)).toBe(expected)
  })
})

describe('errorMessage', () => {
  it('prefers the readable message inside a structured detail', () => {
    const detail = {
      error: 'oauth_discovery_failed',
      message: 'oauth_discovery_failed: OAuthDiscoveryError: no PKCE support',
    }
    const error = new ApiError(JSON.stringify(detail), 502, [], detail)
    expect(errorMessage(error, 'fallback')).toBe('no PKCE support')
  })

  it('falls back to the error message, then to the fallback', () => {
    expect(errorMessage(new ApiError('plain', 400), 'fallback')).toBe('plain')
    expect(errorMessage('not an error', 'fallback')).toBe('fallback')
  })
})

describe('oauthDiscoveryDetail', () => {
  it('reads the endpoints and the redirect URL out of the failure', () => {
    const detail = {
      manual_client: true,
      message: 'oauth_discovery_failed: no registration_endpoint; configure PUT /x/oauth/client',
      authorization_endpoint: 'https://as/authorize',
      token_endpoint: 'https://as/token',
      issuer: 'https://as',
      redirect_uri: 'https://agnes/cb',
    }
    expect(oauthDiscoveryDetail(new ApiError('x', 502, [], detail))).toEqual({
      message: 'no registration_endpoint',
      authorizationEndpoint: 'https://as/authorize',
      tokenEndpoint: 'https://as/token',
      issuer: 'https://as',
      redirectUri: 'https://agnes/cb',
    })
  })

  it('does not offer the manual form for a failure that cannot be fixed by pasting details', () => {
    const detail = {
      manual_client: false,
      message: 'oauth_discovery_failed: configure PUT /x/oauth/client',
    }
    expect(oauthDiscoveryDetail(new ApiError('x', 502, [], detail))).toBeNull()
    expect(oauthDiscoveryDetail(new Error('boom'))).toBeNull()
  })
})

describe('isPublicUrlMissing', () => {
  it('recognises the failure by its code, not its wording', () => {
    const detail = { error: 'public_url_not_configured', message: 'reworded' }
    expect(isPublicUrlMissing(new ApiError('x', 409, [], detail))).toBe(true)
    const other = { error: 'vault_key_not_configured', message: 'server.public_url' }
    expect(isPublicUrlMissing(new ApiError('x', 409, [], other))).toBe(false)
    expect(isPublicUrlMissing(new Error('server.public_url'))).toBe(false)
  })
})

describe('toDiscoveredTools', () => {
  it('treats an unannotated tool as not read-only', () => {
    expect(
      toDiscoveredTools({
        tools: [
          { name: 'a', description: 'd', input_schema: { type: 'object' }, read_only: true },
          { name: 'b' },
        ],
      }),
    ).toEqual([
      { name: 'a', description: 'd', inputSchema: { type: 'object' }, readOnly: true },
      { name: 'b', description: null, inputSchema: null, readOnly: false },
    ])
  })
})
