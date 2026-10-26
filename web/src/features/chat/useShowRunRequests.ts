import { useEffect } from 'react'
import { SHOW_RUN_MESSAGE } from '../agent-conversation/model'

const runIdOf = (detail: unknown): string | null => {
  if (typeof detail !== 'object' || detail === null) return null
  const runId: unknown = Reflect.get(detail, 'runId')
  return typeof runId === 'string' && runId ? runId : null
}

export const useShowRunRequests = (onShow: (runId: string) => void) => {
  useEffect(() => {
    const onEvent = (event: Event) => {
      const runId = runIdOf(event instanceof CustomEvent ? event.detail : null)
      if (runId) onShow(runId)
    }
    const onMessage = (event: MessageEvent) => {
      if (event.origin !== window.location.origin || window.parent === window) return
      if (event.source !== window.parent) return
      const data: unknown = event.data
      if (typeof data !== 'object' || data === null) return
      if (Reflect.get(data, 'type') !== SHOW_RUN_MESSAGE) return
      const runId = runIdOf(data)
      if (runId) onShow(runId)
    }
    window.addEventListener(SHOW_RUN_MESSAGE, onEvent)
    window.addEventListener('message', onMessage)
    return () => {
      window.removeEventListener(SHOW_RUN_MESSAGE, onEvent)
      window.removeEventListener('message', onMessage)
    }
  }, [onShow])
}
