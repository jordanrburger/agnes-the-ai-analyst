import { MutationObserver } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createQueryClient } from './queryClient'

const { error } = vi.hoisted(() => ({ error: vi.fn() }))
vi.mock('../patterns/toast', () => ({ toast: { error } }))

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
})
