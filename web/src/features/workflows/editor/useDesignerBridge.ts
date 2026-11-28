import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { pluralize } from '../../../patterns/pluralize'
import { toast } from '../../../patterns/toast'
import {
  WORKFLOW_FRAME_READY_MESSAGE,
  WORKFLOW_WORKING_COPY_MESSAGE,
  WORKFLOW_PROPOSED_MESSAGE,
  proposedOps,
} from '../../chat/workflowPropose'
import { WORKFLOW_SAVED_MESSAGE, WORKFLOW_TURN_END_MESSAGE, savedVersionOf } from '../designer'
import type { EditOp } from '../types'
import { stepsOf } from './ops'
import type { WorkflowEditor } from './useWorkflowEditor'
import { proposalTaken, takeProposal } from './workingCopyStore'

export const HIGHLIGHT_MS = 4_000

const OP_KINDS: ReadonlySet<string> = new Set([
  'set',
  'set_binding',
  'remove_binding',
  'insert',
  'move',
  'delete',
  'add_case',
  'remove_case',
  'add_branch',
  'remove_branch',
])

const NOTHING: ReadonlySet<string> = new Set()

const NOT_UNDONE =
  'Nothing was undone: you changed something since. Use Undo above the diagram to step back.'

export interface Proposal {
  ops: EditOp[]
  baseVersion: number
  id: string | null
  turn: string | null
}

const idOf = (value: unknown): string | null =>
  typeof value === 'string' && value.length > 0 && value.length <= 200 ? value : null

export function proposalOf(message: Record<string, unknown>, artifactId: string): Proposal | null {
  if (message.type !== WORKFLOW_PROPOSED_MESSAGE || message.artifactId !== artifactId) return null
  const { baseVersion } = message
  if (typeof baseVersion !== 'number' || !Number.isInteger(baseVersion) || baseVersion < 1)
    return null
  const ops = proposedOps(message.ops)
  if (!ops || !ops.every((op) => typeof op.op === 'string' && OP_KINDS.has(op.op))) return null
  return {
    ops: ops as unknown as EditOp[],
    baseVersion,
    id: idOf(message.proposalId),
    turn: idOf(message.turnId),
  }
}

export function stepsTouched(ops: readonly EditOp[]): Set<string> {
  const out = new Set<string>()
  for (const op of ops) {
    if (op.op === 'insert') {
      if (op.name) out.add(op.name)
    } else if ('step' in op && typeof op.step === 'string' && op.step) out.add(op.step)
  }
  return out
}

export function changeText(ops: readonly EditOp[]): string {
  const unnamed = ops.filter((op) => op.op === 'insert' && !op.name).length
  const count = stepsTouched(ops).size + unnamed
  return count === 0
    ? 'The designer changed the workflow.'
    : `The designer changed ${pluralize(count, 'step')}.`
}

interface Mark {
  key: object
  names: ReadonlySet<string>
  before: ReadonlySet<string>
}

export interface DesignerBridge {
  onMessage: (message: Record<string, unknown>, source: MessageEventSource | null) => void
  highlighted: ReadonlySet<string>
}

export function useDesignerBridge({
  artifactId,
  editor,
  headYaml,
  selectedStep = null,
  onProposed,
  onSaved,
}: {
  artifactId: string
  editor: WorkflowEditor
  headYaml: string | null
  selectedStep?: string | null
  onProposed?: () => void
  onSaved?: (version: number | null) => void
}): DesignerBridge {
  const editorRef = useRef(editor)
  editorRef.current = editor
  const frame = useRef<Window | null>(null)
  const turn = useRef<object | null>(null)
  const dismiss = useRef<(() => void) | null>(null)
  const markRef = useRef<Mark | null>(null)
  const [mark, setMark] = useState<Mark | null>(null)
  const [highlighted, setHighlighted] = useState<ReadonlySet<string>>(NOTHING)

  const { preview, base, checking, dirty } = editor
  const fresh = preview !== null && preview.base_version === base && !checking ? preview.yaml : null
  const yaml = fresh ?? (dirty ? null : headYaml)
  const copy = useMemo(
    () =>
      yaml
        ? {
            type: WORKFLOW_WORKING_COPY_MESSAGE,
            artifactId,
            baseVersion: base,
            yaml,
            ...(selectedStep ? { selectedStep } : {}),
          }
        : null,
    [artifactId, base, yaml, selectedStep],
  )
  const copyRef = useRef(copy)
  useEffect(() => {
    if (!copy) return
    copyRef.current = copy
    frame.current?.postMessage(copy, window.location.origin)
  }, [copy])

  useEffect(() => {
    if (!mark || checking) return
    const after = new Set(stepsOf(preview?.definition).keys())
    const names = new Set(
      [...mark.names, ...[...after].filter((name) => !mark.before.has(name))].filter((name) =>
        after.has(name),
      ),
    )
    setMark(null)
    setHighlighted(names.size > 0 ? names : NOTHING)
  }, [mark, checking, preview])

  useEffect(() => {
    if (highlighted.size === 0) return
    const timer = window.setTimeout(() => setHighlighted(NOTHING), HIGHLIGHT_MS)
    return () => window.clearTimeout(timer)
  }, [highlighted])

  useEffect(() => () => dismiss.current?.(), [])

  const onMessage = useCallback(
    (message: Record<string, unknown>, source: MessageEventSource | null) => {
      if (message.artifactId !== artifactId) return
      if (message.type === WORKFLOW_FRAME_READY_MESSAGE) {
        frame.current = source && 'postMessage' in source ? (source as Window) : null
        turn.current = null
        if (copyRef.current) frame.current?.postMessage(copyRef.current, window.location.origin)
        return
      }
      if (message.type === WORKFLOW_TURN_END_MESSAGE) {
        turn.current = null
        return
      }
      if (message.type === WORKFLOW_SAVED_MESSAGE) {
        turn.current = null
        onSaved?.(savedVersionOf(message, artifactId))
        return
      }
      const proposal = proposalOf(message, artifactId)
      if (!proposal) return
      if (proposal.id && proposalTaken(artifactId, proposal.id)) return
      const current = editorRef.current
      if (proposal.baseVersion !== current.base) {
        toast.warning(
          `The designer worked on version ${proposal.baseVersion}, but your changes now start from version ${current.base}, so nothing was changed. Ask it again.`,
        )
        return
      }
      if (proposal.id) takeProposal(artifactId, proposal.id)
      const key = proposal.turn ? { turn: proposal.turn } : {}
      const replaces = proposal.turn ? current.groupFor(proposal.turn) : turn.current
      turn.current = key
      const earlier = replaces && markRef.current?.key === replaces ? markRef.current : null
      const next: Mark = {
        key,
        names: stepsTouched(proposal.ops),
        before: earlier?.before ?? new Set(stepsOf(current.preview?.definition).keys()),
      }
      current.applyGroup(proposal.ops, key, replaces)
      markRef.current = next
      setMark(next)
      onProposed?.()
      dismiss.current?.()
      dismiss.current = toast.success(changeText(proposal.ops), {
        action: {
          label: 'Undo',
          onClick: () => {
            const latest = editorRef.current
            if (latest.lastGroup !== key) {
              toast.warning(NOT_UNDONE)
              return
            }
            latest.undo()
            setHighlighted(NOTHING)
          },
        },
      })
    },
    [artifactId, onProposed, onSaved],
  )

  return useMemo(() => ({ onMessage, highlighted }), [onMessage, highlighted])
}
