import { describe, expect, it, vi } from 'vitest'
import type { ApiClient } from '../../api/client'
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
