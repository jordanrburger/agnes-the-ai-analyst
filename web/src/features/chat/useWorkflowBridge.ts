import { useCallback, useEffect, useRef } from 'react'
import type { ServerFrame } from '../../api/chatFrames'
import { WORKFLOW_SAVED_MESSAGE, WORKFLOW_TURN_END_MESSAGE } from '../workflows/designer'
import { bareToolName } from './dataApp'
import { unwrapped } from './toolText'

const UPDATE_TOOL = 'workflow_update'

function tell(message: Record<string, unknown>) {
  if (window.parent === window) return
  try {
    window.parent.postMessage(message, window.location.origin)
  } catch {
    return
  }
}

export function useWorkflowBridge(artifactId: string | null | undefined) {
  const calls = useRef(new Map<string, unknown>())
  const sent = useRef(new Set<string>())

  useEffect(() => {
    if (!artifactId) return
    const onTurnEnd = () => tell({ type: WORKFLOW_TURN_END_MESSAGE, artifactId })
    document.addEventListener('agnes:turn-end', onTurnEnd)
    return () => document.removeEventListener('agnes:turn-end', onTurnEnd)
  }, [artifactId])

  return useCallback(
    (frame: ServerFrame) => {
      if (!artifactId) return
      if (frame.type === 'tool_call') {
        if (frame.tool_use_id && bareToolName(frame.tool ?? '') === UPDATE_TOOL) {
          calls.current.set(frame.tool_use_id, frame.args?.artifact_id)
        }
        return
      }
      if (frame.type !== 'tool_result') return
      const id = frame.tool_use_id
      if (!id || !calls.current.has(id) || sent.current.has(id)) return
      const target = calls.current.get(id)
      calls.current.delete(id)
      sent.current.add(id)
      if (frame.is_error || target !== artifactId) return
      const outcome: unknown = unwrapped(frame.result ?? null)
      const version =
        typeof outcome === 'object' && outcome !== null
          ? (outcome as Record<string, unknown>).version_number
          : undefined
      tell(
        typeof version === 'number' && Number.isInteger(version) && version > 0
          ? { type: WORKFLOW_SAVED_MESSAGE, artifactId, version }
          : { type: WORKFLOW_SAVED_MESSAGE, artifactId },
      )
    },
    [artifactId],
  )
}
