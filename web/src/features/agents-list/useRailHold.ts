import { useEffect } from 'react'

const RAIL_HOLD_ATTR = 'data-rail-hold'

export function useRailHold(active: boolean) {
  useEffect(() => {
    if (!active) return
    const root = document.documentElement
    root.setAttribute(RAIL_HOLD_ATTR, 'collapsed')
    return () => root.removeAttribute(RAIL_HOLD_ATTR)
  }, [active])
}
