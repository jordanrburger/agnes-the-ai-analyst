import { useEffect } from 'react'

const RAIL_VIEW_ALL = '#rail-agents .rail-history-all'

export function useRailAgentCount(count: number | null) {
  useEffect(() => {
    const link = document.querySelector<HTMLElement>(RAIL_VIEW_ALL)
    if (!link || count === null) return
    link.textContent = `View all ${count}`
    return () => {
      link.textContent = 'View all'
    }
  }, [count])
}
