import { useCallback, useEffect, useRef } from 'react'

export const useDebouncedCall = (fn: (() => void) | undefined, ms: number) => {
  const timer = useRef<number | null>(null)
  const latest = useRef(fn)
  useEffect(() => {
    latest.current = fn
  })
  useEffect(
    () => () => {
      if (timer.current !== null) window.clearTimeout(timer.current)
    },
    [],
  )
  return useCallback(() => {
    if (timer.current !== null) window.clearTimeout(timer.current)
    timer.current = window.setTimeout(() => latest.current?.(), ms)
  }, [ms])
}
