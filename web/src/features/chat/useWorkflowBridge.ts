import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { JsonValue, ServerFrame, WorkingCopy } from '../../api/chatFrames'
import {
  WORKFLOW_RENAMED_MESSAGE,
  WORKFLOW_SAVED_MESSAGE,
  WORKFLOW_TURN_END_MESSAGE,
} from '../workflows/designer'
import { bareToolName } from './dataApp'
import type { TranscriptItem } from './model'
import { messageText } from './segments'
import { unwrapped } from './toolText'
import {
  CLEAR_COMMAND,
  WORKFLOW_CONVERSATION_MESSAGE,
  WORKFLOW_FRAME_READY_MESSAGE,
  WORKFLOW_PROPOSED_MESSAGE,
  WORKING_COPY_WAIT_MS,
  WorkingCopyMissing,
  designerAskFrom,
  proposedOps,
  startOverAsked,
  tellParent as tell,
  workingCopyFrom,
  type DesignerAsk,
  type StartOverState,
} from './workflowPropose'

const UPDATE_TOOL = 'workflow_update'
const PREVIEW_TOOL = 'workflow_edit_preview'
const SETTINGS_TOOL = 'artifact_settings'

interface PreviewCall {
  artifactId: unknown
  ops: unknown
  baseVersion: number | null
  turnId: string | null
}

const refusedPreview = (result: JsonValue | undefined): boolean => {
  const outcome = unwrapped(result ?? null)
  return (
    typeof outcome === 'object' &&
    outcome !== null &&
    !Array.isArray(outcome) &&
    (outcome as Record<string, unknown>).refused === true
  )
}

const versionOf = (value: unknown): number | null =>
  typeof value === 'number' && Number.isInteger(value) && value > 0 ? value : null

export interface WorkflowBridge {
  onFrame: (frame: ServerFrame) => void
  workingCopy: () => Promise<WorkingCopy | null>
  asks: readonly DesignerAsk[]
  takeAsk: (id: string) => void
  startOvers: number
}

// What the box holds after an ask fills it. What the person already typed is
// never thrown away: a single letter typed on the folded dock carries on the
// draft, a longer ask goes after it.
export function withPrefill(draft: string, text: string): string {
  if (!draft.trim()) return text
  return text.length === 1 ? draft + text : `${draft}\n\n${text}`
}

export function useDesignerAsks({
  asks,
  ready,
  take,
  prefill,
  send,
}: {
  asks: readonly DesignerAsk[]
  ready: boolean
  take: (id: string) => void
  prefill: (text: string) => void
  send: (text: string) => void
}) {
  const latest = useRef({ take, prefill, send })
  useEffect(() => {
    latest.current = { take, prefill, send }
  })
  useEffect(() => {
    if (!ready) return
    for (const ask of asks) {
      const now = latest.current
      now.take(ask.id)
      if (ask.send) now.send(ask.text)
      else now.prefill(ask.text)
    }
  }, [asks, ready])
}

export function talkedSinceClear(items: readonly TranscriptItem[]): boolean {
  for (let index = items.length - 1; index >= 0; index -= 1) {
    const item = items[index]
    if (item?.kind === 'cleared') return false
    if (item?.kind === 'message') return true
  }
  return false
}

export const CLEARING_LABEL = 'Clearing the context…'

const isPendingClear = (item: TranscriptItem): boolean =>
  item.kind === 'message' &&
  item.message.role === 'user' &&
  item.message.status !== 'failed' &&
  messageText(item.message.parts).trim() === CLEAR_COMMAND

export function withoutPendingClear(items: TranscriptItem[]): TranscriptItem[] {
  return items.some(isPendingClear) ? items.filter((item) => !isPendingClear(item)) : items
}

export function useStartOverSend({ asks, send }: { asks: number; send: () => void }) {
  const latest = useRef(send)
  useEffect(() => {
    latest.current = send
  })
  const seen = useRef(asks)
  useEffect(() => {
    if (asks === seen.current) return
    seen.current = asks
    latest.current()
  }, [asks])
}

export function useReportStartOver(
  artifactId: string | null | undefined,
  propose: boolean,
  state: StartOverState,
) {
  useEffect(() => {
    if (!propose || !artifactId) return
    tell({ type: WORKFLOW_CONVERSATION_MESSAGE, artifactId, startOver: state })
  }, [artifactId, propose, state])
}

export function useWorkflowBridge(
  artifactId: string | null | undefined,
  propose = false,
): WorkflowBridge {
  const calls = useRef(new Map<string, unknown>())
  const renames = useRef(new Map<string, unknown>())
  const previews = useRef(new Map<string, PreviewCall>())
  const sent = useRef(new Set<string>())
  const latest = useRef<WorkingCopy | null>(null)
  const sentBase = useRef<number | null>(null)
  const waiting = useRef(new Set<(copy: WorkingCopy) => void>())
  const taken = useRef(new Set<string>())
  const [asks, setAsks] = useState<readonly DesignerAsk[]>([])
  const [startOvers, setStartOvers] = useState(0)
  const takeAsk = useCallback(
    (id: string) => setAsks((prev) => prev.filter((ask) => ask.id !== id)),
    [],
  )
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
      if (startOverAsked(event.data, artifactId)) {
        setStartOvers((count) => count + 1)
        return
      }
      const asked = designerAskFrom(event.data, artifactId)
      if (asked !== null) {
        if (taken.current.has(asked.id)) return
        taken.current.add(asked.id)
        setAsks((prev) => [...prev, asked])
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
      if (refusedPreview(frame.result)) return
      const ops = proposedOps(call.ops)
      if (!ops) return
      tell({
        type: WORKFLOW_PROPOSED_MESSAGE,
        artifactId,
        ops,
        proposalId: id,
        ...(call.turnId ? { turnId: call.turnId } : {}),
        ...(call.baseVersion === null ? {} : { baseVersion: call.baseVersion }),
      })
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
        } else if (
          frame.tool_use_id &&
          tool === SETTINGS_TOOL &&
          typeof frame.args?.title === 'string'
        ) {
          renames.current.set(frame.tool_use_id, frame.args.artifact_id)
        } else if (frame.tool_use_id && proposing && tool === PREVIEW_TOOL) {
          previews.current.set(frame.tool_use_id, {
            artifactId: frame.args?.artifact_id,
            ops: frame.args?.ops,
            baseVersion: versionOf(frame.args?.base_version) ?? sentBase.current,
            turnId: frame.turn_id ?? null,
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
      if (renames.current.has(id)) {
        const renamed = renames.current.get(id)
        renames.current.delete(id)
        sent.current.add(id)
        if (!frame.is_error && renamed === artifactId)
          tell({ type: WORKFLOW_RENAMED_MESSAGE, artifactId })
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
    () => ({ onFrame, workingCopy, asks, takeAsk, startOvers }),
    [onFrame, workingCopy, asks, takeAsk, startOvers],
  )
}
