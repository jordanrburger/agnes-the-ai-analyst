import { useEffect } from 'react'

export const useAskAnywhere = (enabled: boolean) => {
  useEffect(() => {
    if (!enabled) return
    let mounted = true
    void import('./install').then(({ installAskAnywhere }) => {
      if (mounted) installAskAnywhere()
    })
    return () => {
      mounted = false
    }
  }, [enabled])
}
