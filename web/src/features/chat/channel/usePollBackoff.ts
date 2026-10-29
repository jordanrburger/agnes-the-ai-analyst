import { useCallback, useRef } from 'react'
import { lockCodeOf } from './channelCopy'

export const usePollBackoff = (delayOf: (visible: boolean, failures: number) => number) => {
  const failures = useRef(0)
  const track = useCallback(
    <T>(run: () => Promise<T>) =>
      async (): Promise<T> => {
        try {
          const result = await run()
          failures.current = 0
          return result
        } catch (error) {
          failures.current += 1
          throw error
        }
      },
    [],
  )
  const interval = useCallback(
    (query: { state: { error: unknown } }): number | false =>
      lockCodeOf(query.state.error)
        ? false
        : delayOf(document.visibilityState === 'visible', failures.current),
    [delayOf],
  )
  return { track, interval }
}
