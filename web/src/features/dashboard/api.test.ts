import { describe, expect, it, vi } from 'vitest'
import { createApiClient, type ApiClient } from '../../api/client'
import { homeDashboardApi } from './api'

const failing = (status: number, detail: unknown) => {
  const GET = vi.fn(async () => ({ error: { detail }, response: new Response(null, { status }) }))
  return { api: { GET } as unknown as ApiClient, GET }
}

describe('Home agents when agent profiles are off', () => {
  it('reads an empty list when the server says agents are turned off', async () => {
    const { api } = failing(403, { kind: 'agent_profiles_disabled' })
    const client = homeDashboardApi(api)
    await expect(client.agents()).resolves.toEqual([])
    await expect(client.schedules()).resolves.toEqual([])
  })

  it('does not ask the server when the page knows agents are off', async () => {
    const { api, GET } = failing(500, null)
    const client = homeDashboardApi(api, { artifacts: true, agents: false })
    await expect(client.agents()).resolves.toEqual([])
    await expect(client.schedules()).resolves.toEqual([])
    expect(GET).not.toHaveBeenCalled()
  })

  it('still fails on any other error', async () => {
    const { api } = failing(403, { kind: 'forbidden' })
    await expect(homeDashboardApi(api).agents()).rejects.toThrow()
  })
})

describe('pinFromQuery', () => {
  const run = async (status: number) => {
    const posts: { url: string; body: unknown }[] = []
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = new Request(input, init)
      posts.push({ url: new URL(req.url).pathname, body: await req.json() })
      return new Response(JSON.stringify({ id: 'p1' }), {
        status,
        headers: { 'Content-Type': 'application/json' },
      })
    })
    const api = createApiClient('csrf', 'http://localhost')
    const out = await homeDashboardApi(api).pinFromQuery({ sql: 'select 1', title: 'One' })
    vi.unstubAllGlobals()
    return { out, posts }
  }

  it('posts the statement and title, and reads 201 as new', async () => {
    const { out, posts } = await run(201)
    expect(posts).toEqual([
      { url: '/api/me/home/pins/from-query', body: { sql: 'select 1', title: 'One' } },
    ])
    expect(out.reused).toBe(false)
  })

  it('reads 200 as already on Home', async () => {
    expect((await run(200)).out.reused).toBe(true)
  })
})
