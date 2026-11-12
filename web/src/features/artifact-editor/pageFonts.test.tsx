import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

describe('face loading after failures', () => {
  let outcomes: boolean[]
  let added: ReturnType<typeof vi.fn>
  let attempts: number

  beforeEach(() => {
    vi.resetModules()
    vi.useFakeTimers()
    outcomes = []
    attempts = 0
    added = vi.fn()
    class FakeFace {
      constructor(
        readonly family: string,
        readonly source: string,
      ) {}
      load() {
        attempts += 1
        return outcomes.shift() === false
          ? Promise.reject(new Error('offline'))
          : Promise.resolve(this)
      }
    }
    vi.stubGlobal('FontFace', FakeFace)
    Object.defineProperty(document, 'fonts', { value: { add: added }, configurable: true })
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllGlobals()
    Reflect.deleteProperty(document, 'fonts')
  })

  it('loads a preview face once connectivity returns after repeated failures', async () => {
    const { ensurePreviewFaces } = await import('./pageFonts')
    outcomes = [false, false]
    ensurePreviewFaces(['inter'])
    await vi.advanceTimersByTimeAsync(31_000)
    ensurePreviewFaces(['inter'])
    await vi.advanceTimersByTimeAsync(31_000)
    expect(added).not.toHaveBeenCalled()
    ensurePreviewFaces(['inter'])
    await vi.advanceTimersByTimeAsync(0)
    expect(added).toHaveBeenCalledTimes(1)
  })

  it('loads a selected document font after earlier failures', async () => {
    const { ensurePreviewFaces, ensureFonts } = await import('./pageFonts')
    outcomes = [false]
    ensurePreviewFaces(['inter'])
    await vi.advanceTimersByTimeAsync(31_000)
    ensureFonts(['inter'])
    await vi.advanceTimersByTimeAsync(0)
    expect(added).toHaveBeenCalled()
  })

  it('does not hammer a failing face within the retry window', async () => {
    const { ensurePreviewFaces } = await import('./pageFonts')
    outcomes = [false, false, false]
    ensurePreviewFaces(['inter'])
    await vi.advanceTimersByTimeAsync(0)
    const first = attempts
    ensurePreviewFaces(['inter'])
    await vi.advanceTimersByTimeAsync(0)
    expect(attempts).toBe(first)
  })
})
