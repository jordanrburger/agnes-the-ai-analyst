import { useEffect } from 'react'

export const EMBEDDED_UNAVAILABLE = 'agnes:embedded-unavailable'

export function useTellPaneUnavailable(unavailable: boolean, framed: boolean | undefined): void {
  useEffect(() => {
    if (!unavailable || !framed || window.parent === window) return
    window.parent.postMessage({ type: EMBEDDED_UNAVAILABLE }, window.location.origin)
  }, [unavailable, framed])
}
