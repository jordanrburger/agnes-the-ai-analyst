import { useEffect, useRef } from 'react'

interface RailRow {
  agent_id: string
}

interface RailTopic {
  session_id: string
}

interface RailAgents {
  onOpen: (handler: ((row: RailRow, topic?: RailTopic) => void) | null) => void
}

export function useRailOpensHere(open: (agentId: string, topic?: RailTopic) => void) {
  const latest = useRef(open)
  latest.current = open
  useEffect(() => {
    let rail: RailAgents | undefined
    const attach = () => {
      rail = (window as unknown as { railAgents?: RailAgents }).railAgents
      rail?.onOpen((row, topic) => latest.current(row.agent_id, topic))
    }
    attach()
    if (!rail) window.addEventListener('load', attach, { once: true })
    window.addEventListener('agnes:rail-agents-ready', attach)
    return () => {
      window.removeEventListener('load', attach)
      window.removeEventListener('agnes:rail-agents-ready', attach)
      rail?.onOpen(null)
    }
  }, [])
}
