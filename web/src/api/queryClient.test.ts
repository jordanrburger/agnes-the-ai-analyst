import { MutationObserver, QueryObserver } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from './errors'
import {
  createQueryClient,
  reloadQueriesWhenServerIsBack,
  retryWhileServerIsAway,
  serverUnavailable,
} from './queryClient'

const { error, success } = vi.hoisted(() => ({ error: vi.fn(), success: vi.fn() }))
vi.mock('../patterns/toast', () => ({ toast: { error, success } }))
vi.mock('./reloadWhenBack', () => ({ serverIsBack: () => Promise.resolve() }))

const fail = () => Promise.reject(new Error('Name already taken'))

async function run(options: ConstructorParameters<typeof MutationObserver>[1]) {
  const observer = new MutationObserver(createQueryClient(), options)
  await observer.mutate(undefined).catch(() => undefined)
}

describe('mutation-feedback default', () => {
  beforeEach(() => error.mockClear())

  it('reports a failure nobody handles with the server detail', async () => {
    await run({ mutationFn: fail })
    expect(error).toHaveBeenCalledTimes(1)
    expect(error).toHaveBeenCalledWith(
      expect.stringContaining('Name already taken'),
      expect.anything(),
    )
  })

  it('stays quiet when the mutation handles its own error', async () => {
    await run({ mutationFn: fail, onError: () => undefined })
    await run({ mutationFn: fail, meta: { errorShownInline: true } })
    expect(error).not.toHaveBeenCalled()
  })

  it('says a declared success only while the rollout switch is on', async () => {
    const said = 'Declared success'
    const declared = {
      mutationFn: () => Promise.resolve({ status: 'ok' }),
      meta: { success: said },
    }
    success.mockClear()
    await run(declared)
    expect(success).not.toHaveBeenCalled()
    vi.stubGlobal('document', {
      getElementById: () => ({
        textContent: JSON.stringify({ switches: { mutation_success_toast: true } }),
      }),
    })
    try {
      await run(declared)
      await run({ mutationFn: () => Promise.resolve(1), meta: { success: { inPlace: true } } })
      await run({
        mutationFn: () => Promise.resolve({ status: 'ok' }),
        meta: { success: (data: unknown) => `from ${(data as { status: string }).status}` },
      })
      expect(success.mock.calls).toEqual([[said], ['from ok']])
    } finally {
      vi.unstubAllGlobals()
    }
  })
})

describe('a server that is away', () => {
  const away = (status: number, body: unknown) => new ApiError('x', status, [], undefined, body)

  it('is the proxy restart answer, a gateway error without JSON or a failed fetch', () => {
    const restarting = { error: 'server_upgrading', detail: 'Agnes is upgrading.', retry_after: 15 }
    expect(serverUnavailable(away(503, restarting))).toBe(true)
    expect(serverUnavailable(away(502, ''))).toBe(true)
    expect(serverUnavailable(new TypeError('Failed to fetch'))).toBe(true)
    expect(retryWhileServerIsAway(3, away(503, restarting))).toBe(true)
  })

  it('loads what failed during the restart again once the server answers, retries or not', async () => {
    const client = createQueryClient()
    const stop = reloadQueriesWhenServerIsBack(client)
    const restarting = away(503, { error: 'server_upgrading' })
    const queryFn = vi.fn().mockRejectedValueOnce(restarting).mockResolvedValue('files')
    const observer = new QueryObserver(client, { queryKey: ['panel'], queryFn, retry: false })
    await new Promise<void>((loaded) => {
      const unsubscribe = observer.subscribe((result) => {
        if (result.data !== 'files') return
        unsubscribe()
        loaded()
      })
    })
    expect(queryFn).toHaveBeenCalledTimes(2)
    stop()
  })

  it('is not an error the app itself answered with', () => {
    expect(serverUnavailable(away(502, { detail: 'introspect_failed' }))).toBe(false)
    expect(serverUnavailable(away(503, undefined))).toBe(false)
    expect(serverUnavailable(away(404, ''))).toBe(false)
    expect(
      serverUnavailable(new TypeError("Cannot read properties of undefined (reading 'id')")),
    ).toBe(false)
    expect(retryWhileServerIsAway(0, away(502, { detail: 'introspect_failed' }))).toBe(false)
  })
})
