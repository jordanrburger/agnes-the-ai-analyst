import { describe, expect, it, vi } from 'vitest'
import { lastWorkingSha, startLastWorking } from './lastWorking'
import { ApiError } from '../../api/errors'
import type { DataAppDeployment } from './types'

function dep(over: Partial<DataAppDeployment>): DataAppDeployment {
  return {
    id: over.sha ?? 'x',
    sha: 'x',
    mode: 'internal',
    ref: 'main',
    trigger: 'manual',
    triggered_by: 'u1',
    started_at: '2026-11-20T10:00:00Z',
    finished_at: '2026-11-20T10:01:00Z',
    state: 'succeeded',
    error: '',
    rollback_of: null,
    approval_state: 'approved',
    note: '',
    ...over,
  }
}

describe('lastWorkingSha', () => {
  it('skips a failed newer build and returns the one that served', () => {
    const list = [
      dep({ sha: 'b', state: 'failed', finished_at: '2026-11-21T10:00:00Z' }),
      dep({ sha: 'a', state: 'succeeded' }),
    ]
    expect(lastWorkingSha(list, 'b')).toBe('a')
  })

  it('ignores draft builds', () => {
    expect(lastWorkingSha([dep({ sha: 'd', mode: 'dev' })], 'd')).toBeNull()
  })

  it('has nothing to start when no build ever served', () => {
    expect(lastWorkingSha([dep({ sha: 'b', state: 'failed' })], 'b')).toBeNull()
  })

  it('falls back to the recorded commit for apps with no deployment history', () => {
    expect(lastWorkingSha([], 'old')).toBe('old')
  })
})

describe('startLastWorking', () => {
  it('starts the last build that served, not the recorded failed one', async () => {
    const start = vi.fn().mockResolvedValue({})
    const client = {
      deployments: vi.fn().mockResolvedValue({
        deployments: [
          dep({ sha: 'b', state: 'failed', finished_at: '2026-11-21T10:00:00Z' }),
          dep({ sha: 'a' }),
        ],
      }),
      start,
    }
    await startLastWorking(client, 'planner', 'b')
    expect(start).toHaveBeenCalledWith('planner', 'a')
  })

  it('refuses to start when no build ever served', async () => {
    const start = vi.fn()
    const client = {
      deployments: vi.fn().mockResolvedValue({ deployments: [dep({ state: 'failed' })] }),
      start,
    }
    await expect(startLastWorking(client, 'planner', 'x')).rejects.toThrow(/Deploy the latest/)
    expect(start).not.toHaveBeenCalled()
  })
})

describe('startLastWorking without deploy history', () => {
  it('restarts the recorded commit when the instance has no deploy history', async () => {
    const start = vi.fn().mockResolvedValue({})
    const client = {
      deployments: vi
        .fn()
        .mockRejectedValue(
          new ApiError('no history', 501, [], undefined, undefined, 'requires_postgres_backend'),
        ),
      start,
    }
    await startLastWorking(client, 'crm', 'a')
    expect(start).toHaveBeenCalledWith('crm', 'a')
  })

  it('does not start on any other history failure', async () => {
    const start = vi.fn()
    const client = { deployments: vi.fn().mockRejectedValue(new ApiError('boom', 500)), start }
    await expect(startLastWorking(client, 'crm', 'a')).rejects.toThrow('boom')
    expect(start).not.toHaveBeenCalled()
  })
})
