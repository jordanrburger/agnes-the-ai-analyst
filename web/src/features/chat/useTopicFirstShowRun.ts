import { useCallback, useEffect, useState } from 'react'

export interface TopicFirstShowRun {
  topicAgent: string | null
  runsReady: boolean
  showRun: (runId: string) => void
  liveSession: (agentRef: string) => Promise<string | null>
  openSession: (sessionId: string) => void
  onMissing: (runId: string) => void
}

export const useTopicFirstShowRun = ({
  topicAgent,
  runsReady,
  showRun,
  liveSession,
  openSession,
  onMissing,
}: TopicFirstShowRun) => {
  const [waiting, setWaiting] = useState<string | null>(null)
  useEffect(() => {
    if (!waiting || !runsReady) return
    setWaiting(null)
    showRun(waiting)
  }, [waiting, runsReady, showRun])
  return useCallback(
    (runId: string) => {
      if (!topicAgent) {
        showRun(runId)
        return
      }
      setWaiting(runId)
      const giveUp = () => {
        setWaiting(null)
        onMissing(runId)
      }
      liveSession(topicAgent).then((id) => (id ? openSession(id) : giveUp()), giveUp)
    },
    [topicAgent, showRun, liveSession, openSession, onMissing],
  )
}
