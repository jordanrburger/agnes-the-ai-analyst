import { act, render } from '@testing-library/react'
import { afterEach, describe, expect, it, vi, type MockInstance } from 'vitest'
import { TOAST_FADE_MS, TOAST_VISIBLE_MS, ToastStack, useToasts } from './Toaster'

let fire: (text: string) => void = () => {}

function Harness() {
  const { toasts, toast } = useToasts()
  fire = toast
  return <ToastStack toasts={toasts} />
}

/**
 * The handles of the timeouts the hook itself scheduled, told apart from
 * React's own by the two delays only a toast uses.
 */
function toastTimers(setTimeoutSpy: MockInstance): number[] {
  return setTimeoutSpy.mock.calls
    .map((call, i) => [call[1], setTimeoutSpy.mock.results[i]?.value] as const)
    .filter(([delay]) => delay === TOAST_VISIBLE_MS || delay === TOAST_FADE_MS)
    .map(([, handle]) => handle as number)
}

function watch() {
  vi.useFakeTimers()
  return {
    scheduled: vi.spyOn(window, 'setTimeout'),
    cleared: vi.spyOn(window, 'clearTimeout'),
    cancelledFrames: vi.spyOn(window, 'cancelAnimationFrame'),
  }
}

/** Which of the hook's own timeouts were handed to `clearTimeout`. */
function clearedTimers(spies: ReturnType<typeof watch>): number[] {
  const cleared = new Set(spies.cleared.mock.calls.map((c) => c[0]))
  return toastTimers(spies.scheduled).filter((handle) => cleared.has(handle))
}

describe('useToasts', () => {
  afterEach(() => {
    vi.restoreAllMocks()
    vi.useRealTimers()
  })

  it('cancels the work still outstanding when the page goes away', () => {
    const spies = watch()
    const { unmount } = render(<Harness />)
    act(() => fire('Digest created'))

    unmount()

    expect(clearedTimers(spies)).toEqual(toastTimers(spies.scheduled))
    expect(spies.cancelledFrames).toHaveBeenCalled()
  })

  it('does not keep a finished toast’s timers to the end of the page', () => {
    const spies = watch()
    const { unmount } = render(<Harness />)
    act(() => fire('Digest created'))
    act(() => vi.advanceTimersByTime(TOAST_VISIBLE_MS + TOAST_FADE_MS + 1))

    unmount()

    expect(toastTimers(spies.scheduled)).toHaveLength(2)
    expect(clearedTimers(spies)).toEqual([])
  })
})
