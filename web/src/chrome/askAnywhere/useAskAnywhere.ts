import { useEffect } from 'react'

export const useAskAnywhere = (enabled: boolean) => {
  useEffect(() => {
    if (enabled) void import('./install')
  }, [enabled])
}
