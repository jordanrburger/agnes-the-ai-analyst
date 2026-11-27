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

describe('adoptExistingTool', () => {
  const TOOL = { name: 'list_issues', description: null, inputSchema: null, readOnly: true }

  function stubTool(existing: Record<string, unknown>) {
    const calls: { method: string; url: string; body: unknown }[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: Request) => {
        const body = input.method === 'PUT' ? await input.json() : null
        calls.push({ method: input.method, url: input.url, body })
        return new Response(JSON.stringify(existing), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      }),
    )
    return calls
  }

  it('turns a disabled tool of the same source back on', async () => {
    const calls = stubTool({
      tool_id: 'src__list_issues',
      source_id: 'src',
      original_name: 'list_issues',
      mode: 'passthrough',
      enabled: false,
    })
    await mcpSourcesApi(createApiClient('t', 'http://localhost')).adoptExistingTool('src', TOOL)
    expect(calls.map((c) => c.method)).toEqual(['GET', 'PUT'])
    expect(calls[1]?.body).toEqual({ enabled: true })
  })

  it('leaves an enabled tool of the same source alone', async () => {
    const calls = stubTool({
      tool_id: 'src__list_issues',
      source_id: 'src',
      original_name: 'list_issues',
      mode: 'passthrough',
      enabled: true,
    })
    await mcpSourcesApi(createApiClient('t', 'http://localhost')).adoptExistingTool('src', TOOL)
    expect(calls.map((c) => c.method)).toEqual(['GET'])
  })

  it('marks a read-only tool mutating when the upstream tool now writes', async () => {
    const calls = stubTool({
      tool_id: 'src__list_issues',
      source_id: 'src',
      original_name: 'list_issues',
      mode: 'passthrough',
      mutating: false,
      enabled: true,
    })
    await mcpSourcesApi(createApiClient('t', 'http://localhost')).adoptExistingTool('src', {
      ...TOOL,
      readOnly: false,
    })
    expect(calls.map((c) => c.method)).toEqual(['GET', 'PUT'])
    expect(calls[1]?.body).toEqual({ enabled: true, mutating: true })
  })

  it('never downgrades a mutating tool to read-only', async () => {
    const calls = stubTool({
      tool_id: 'src__list_issues',
      source_id: 'src',
      original_name: 'list_issues',
      mode: 'passthrough',
      mutating: true,
      enabled: false,
    })
    await mcpSourcesApi(createApiClient('t', 'http://localhost')).adoptExistingTool('src', TOOL)
    expect(calls[1]?.body).toEqual({ enabled: true })
  })

  it('refuses a tool that belongs to another source', async () => {
    stubTool({ tool_id: 'src__list_issues', source_id: 'other', enabled: true })
    await expect(
      mcpSourcesApi(createApiClient('t', 'http://localhost')).adoptExistingTool('src', TOOL),
    ).rejects.toThrow('already registered on another source')
  })

  it('refuses a disabled tool of the same source that wraps a different upstream tool', async () => {
    const calls = stubTool({
      tool_id: 'src__list_issues',
      source_id: 'src',
      original_name: 'list_issues_v1',
      enabled: false,
    })
    await expect(
      mcpSourcesApi(createApiClient('t', 'http://localhost')).adoptExistingTool('src', TOOL),
    ).rejects.toThrow('different upstream tool')
    expect(calls.map((c) => c.method)).toEqual(['GET'])
  })

  it('refuses a disabled materialization tool instead of turning it on', async () => {
    const calls = stubTool({
      tool_id: 'src__list_issues',
      source_id: 'src',
      original_name: 'list_issues',
      mode: 'materialize',
      enabled: false,
    })
    await expect(
      mcpSourcesApi(createApiClient('t', 'http://localhost')).adoptExistingTool('src', TOOL),
    ).rejects.toThrow('already registered as a materialize tool')
    expect(calls.map((c) => c.method)).toEqual(['GET'])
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
      scopes: '',
      agentClient: false,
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
