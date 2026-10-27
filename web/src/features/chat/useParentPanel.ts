import { useCallback, useEffect, useState } from 'react'
import {
  PANEL_MESSAGE,
  PANEL_READY_MESSAGE,
  PANEL_STATE_MESSAGE,
} from '../agent-conversation/model'

const tellParent = (message: Record<string, unknown>) =>
  window.parent.postMessage(message, window.location.origin)

export function useParentPanel(enabled: boolean) {
  const [open, setOpen] = useState(false)
  useEffect(() => {
    if (!enabled) return
    const onMessage = (event: MessageEvent) => {
      if (event.origin !== window.location.origin || event.source !== window.parent) return
      const data: unknown = event.data
      if (typeof data !== 'object' || data === null) return
      if (Reflect.get(data, 'type') === PANEL_STATE_MESSAGE)
        setOpen(Reflect.get(data, 'open') === true)
    }
    window.addEventListener('message', onMessage)
    tellParent({ type: PANEL_READY_MESSAGE })
    return () => window.removeEventListener('message', onMessage)
  }, [enabled])
  const toggle = useCallback(() => tellParent({ type: PANEL_MESSAGE, open: 'toggle' }), [])
  const show = useCallback(() => tellParent({ type: PANEL_MESSAGE, open: true }), [])
  return { open, toggle, show }
}
