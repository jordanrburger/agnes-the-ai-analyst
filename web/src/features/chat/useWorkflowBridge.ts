import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { ServerFrame, WorkingCopy } from '../../api/chatFrames'
import { WORKFLOW_SAVED_MESSAGE, WORKFLOW_TURN_END_MESSAGE } from '../workflows/designer'
import { bareToolName } from './dataApp'
import { unwrapped } from './toolText'
import {
  WORKFLOW_FRAME_READY_MESSAGE,
  WORKFLOW_PROPOSED_MESSAGE,
  WORKING_COPY_WAIT_MS,
  WorkingCopyMissing,
  firstAskFrom,
  proposedOps,
  tellParent as tell,
  workingCopyFrom,
} from './workflowPropose'

const UPDATE_TOOL = 'workflow_update'
const PREVIEW_TOOL = 'workflow_edit_preview'

interface PreviewCall {
  artifactId: unknown
  ops: unknown
  baseVersion: number | null
}

export interface WorkflowBridge {
  onFrame: (frame: ServerFrame) => void
  workingCopy: () => Promise<WorkingCopy | null>
  firstAsk: string | null
  clearFirstAsk: () => void
}

export function useFirstAskSend({
  text,
  ready,
  hasTurns,
  send,
  clear,
}: {
  text: string | null
  ready: boolean
  hasTurns: boolean
  send: (text: string) => void
  clear: () => void
}) {
  const latest = useRef({ hasTurns, send, clear })
  useEffect(() => {
    latest.current = { hasTurns, send, clear }
  })
  useEffect(() => {
    if (!text || !ready) return
    const now = latest.current
    now.clear()
    if (!now.hasTurns) now.send(text)
  }, [text, ready])
}

export function useWorkflowBridge(
  artifactId: string | null | undefined,
  propose = false,
): WorkflowBridge {
  const calls = useRef(new Map<string, unknown>())
  const previews = useRef(new Map<string, PreviewCall>())
  const sent = useRef(new Set<string>())
  const latest = useRef<WorkingCopy | null>(null)
  const sentBase = useRef<number | null>(null)
  const waiting = useRef(new Set<(copy: WorkingCopy) => void>())
  const firstTaken = useRef(false)
  const [firstAsk, setFirstAsk] = useState<string | null>(null)
  const clearFirstAsk = useCallback(() => setFirstAsk(null), [])
  const proposing = propose && !!artifactId

  useEffect(() => {
    if (!artifactId) return
    const onTurnEnd = () => tell({ type: WORKFLOW_TURN_END_MESSAGE, artifactId })
    document.addEventListener('agnes:turn-end', onTurnEnd)
    return () => document.removeEventListener('agnes:turn-end', onTurnEnd)
  }, [artifactId])

  useEffect(() => {
    if (!proposing || !artifactId) return
    latest.current = null
    const onMessage = (event: MessageEvent) => {
      if (window.parent === window || event.origin !== window.location.origin) return
      if (event.source !== window.parent) return
      const asked = firstAskFrom(event.data, artifactId)
      if (asked !== null) {
        if (firstTaken.current) return
        firstTaken.current = true
        setFirstAsk(asked)
        return
      }
      const copy = workingCopyFrom(event.data, artifactId)
      if (!copy) return
      latest.current = copy
      const wake = [...waiting.current]
      waiting.current.clear()
      for (const resolve of wake) resolve(copy)
    }
    window.addEventListener('message', onMessage)
    tell({ type: WORKFLOW_FRAME_READY_MESSAGE, artifactId })
    return () => window.removeEventListener('message', onMessage)
  }, [proposing, artifactId])

  const workingCopy = useCallback(async (): Promise<WorkingCopy | null> => {
    if (!proposing || !artifactId) return null
    const copy =
      latest.current ??
      (await new Promise<WorkingCopy | null>((resolve) => {
        const timer = setTimeout(() => {
          waiting.current.delete(wake)
          resolve(null)
        }, WORKING_COPY_WAIT_MS)
        const wake = (next: WorkingCopy) => {
          clearTimeout(timer)
          resolve(next)
        }
        waiting.current.add(wake)
        tell({ type: WORKFLOW_FRAME_READY_MESSAGE, artifactId })
      }))
    if (!copy) throw new WorkingCopyMissing()
    sentBase.current = copy.base_version
    return copy
  }, [proposing, artifactId])

  const handProposal = useCallback(
    (id: string, frame: Extract<ServerFrame, { type: 'tool_result' }>) => {
      const call = previews.current.get(id)
      previews.current.delete(id)
      sent.current.add(id)
      if (!call || frame.is_error || call.artifactId !== artifactId) return
      const ops = proposedOps(call.ops)
      if (!ops) return
      tell(
        call.baseVersion === null
          ? { type: WORKFLOW_PROPOSED_MESSAGE, artifactId, ops }
          : { type: WORKFLOW_PROPOSED_MESSAGE, artifactId, ops, baseVersion: call.baseVersion },
      )
    },
    [artifactId],
  )

  const onFrame = useCallback(
    (frame: ServerFrame) => {
      if (!artifactId) return
      if (frame.type === 'tool_call') {
        const tool = bareToolName(frame.tool ?? '')
        if (frame.tool_use_id && tool === UPDATE_TOOL) {
          calls.current.set(frame.tool_use_id, frame.args?.artifact_id)
        } else if (frame.tool_use_id && proposing && tool === PREVIEW_TOOL) {
          previews.current.set(frame.tool_use_id, {
            artifactId: frame.args?.artifact_id,
            ops: frame.args?.ops,
            baseVersion: sentBase.current,
          })
        }
        return
      }
      if (frame.type !== 'tool_result') return
      const id = frame.tool_use_id
      if (!id || sent.current.has(id)) return
      if (previews.current.has(id)) {
        handProposal(id, frame)
        return
      }
      if (!calls.current.has(id)) return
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
    [artifactId, proposing, handProposal],
  )

  return useMemo(
    () => ({ onFrame, workingCopy, firstAsk, clearFirstAsk }),
    [onFrame, workingCopy, firstAsk, clearFirstAsk],
  )
}
