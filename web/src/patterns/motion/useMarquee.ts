import { useEffect, type RefObject } from 'react'
import { onFrame } from './frameClock'
import { useMotionEnv } from './motionEnv'

export function useMarquee(ref: RefObject<HTMLElement | null>, periodMs: number) {
  const { reduced, hidden } = useMotionEnv()
  useEffect(() => {
    const el = ref.current
    if (!el || reduced || hidden) return
    let stop: (() => void) | null = null
    const tick = (now: number) => {
      const shift = ((now % periodMs) / periodMs) * 50
      el.style.transform = `translate3d(0, -${shift.toFixed(3)}%, 0)`
    }
    const start = () => {
      stop ??= onFrame(tick)
    }
    const pause = () => {
      stop?.()
      stop = null
    }
    const io =
      typeof IntersectionObserver === 'function'
        ? new IntersectionObserver(([entry]) => (entry?.isIntersecting ? start() : pause()))
        : null
    if (io) io.observe(el)
    else start()
    return () => {
      io?.disconnect()
      pause()
      el.style.transform = ''
    }
  }, [ref, periodMs, reduced, hidden])
}
