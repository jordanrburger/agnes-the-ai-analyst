import { MutationObserver } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createQueryClient } from './queryClient'

const { error, success } = vi.hoisted(() => ({ error: vi.fn(), success: vi.fn() }))
vi.mock('../patterns/toast', () => ({ toast: { error, success } }))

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
