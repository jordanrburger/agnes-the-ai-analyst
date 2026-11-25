import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { Definition, EditOp, EditPreview, EditPreviewRequest } from '../types'
import { mergeable, opText, reasonText, stepTitles } from './ops'

export const PREVIEW_DELAY_MS = 600

export interface EditorStart {
  head: number
  from: number
  definition?: Definition
  edited?: boolean
}

export interface PreviewClient {
  previewEdits: (id: string, body: EditPreviewRequest) => Promise<EditPreview>
}

export interface EditConflict {
  op: EditOp
  index: number
  title: string
  detail: string
}

export interface Replayed {
  from: number
  to: number
}

export interface WorkflowEditor {
  base: number
  from: number
  ops: readonly EditOp[]
  preview: EditPreview | null
  previewBase: number | null
  answered: number
  checking: boolean
  failure: unknown
  revision: number
  dirty: boolean
  canUndo: boolean
  canRedo: boolean
  conflicts: readonly EditConflict[]
  replayed: Replayed | null
  titles: ReadonlyMap<string, string>
  lastGroup: object | null
  apply: (op: EditOp) => void
  applyTogether: (run: () => void) => void
  applyGroup: (ops: readonly EditOp[], key: object, replaces?: object | null) => void
  undo: () => void
  redo: () => void
  drop: (conflict: EditConflict) => void
  rebase: (head: number) => void
  restart: (start: EditorStart) => void
  flush: () => void
  retry: () => void
  dismissReplay: () => void
}

interface Unit {
  size: number
  key: object | null
}

interface Undone {
  ops: EditOp[]
  key: object | null
}

interface Core {
  start: EditorStart
  ops: EditOp[]
  units: Unit[]
  redo: Undone[]
  edits: number
  now: boolean
  merge: boolean
  revision: number
  replayed: Replayed | null
  madeOn: { version: number; count: number } | null
}

interface Answer {
  edits: number
  base: number
  preview: EditPreview
  ops: EditOp[]
}

function without(c: Core, key: object): Pick<Core, 'ops' | 'units'> {
  let at = 0
  for (const [index, unit] of c.units.entries()) {
    if (unit.key === key)
      return {
        ops: [...c.ops.slice(0, at), ...c.ops.slice(at + unit.size)],
        units: c.units.filter((_, other) => other !== index),
      }
    at += unit.size
  }
  return { ops: c.ops, units: c.units }
}

function dropAt(units: Unit[], index: number): Unit[] {
  let at = 0
  return units.flatMap((unit) => {
    const inside = index >= at && index < at + unit.size
    at += unit.size
    if (!inside) return [unit]
    return unit.size > 1 ? [{ ...unit, size: unit.size - 1 }] : []
  })
}

function named(ops: EditOp[], preview: EditPreview): EditOp[] {
  let changed = false
  const out = ops.map((op, index) => {
    if (op.op !== 'insert' || op.name) return op
    const result = preview.ops.find((entry) => entry.index === index)
    if (!result?.applied || !result.name) return op
    changed = true
    return { ...op, name: result.name }
  })
  return changed ? out : ops
}

export function useWorkflowEditor({
  client,
  id,
  start,
  scopeFor = [],
  enabled = true,
}: {
  client: PreviewClient
  id: string
  start: EditorStart
  scopeFor?: readonly string[]
  enabled?: boolean
}): WorkflowEditor {
  const [core, setCore] = useState<Core>(() => ({
    start,
    ops: [],
    units: [],
    redo: [],
    edits: 0,
    now: true,
    merge: false,
    revision: 0,
    replayed: null,
    madeOn: null,
  }))
  const [answer, setAnswer] = useState<Answer | null>(null)
  const [failure, setFailure] = useState<{ edits: number; error: unknown } | null>(null)
  const [answered, setAnswered] = useState(0)
  const coreRef = useRef(core)
  coreRef.current = core
  const scopeKey = scopeFor.join('\n')
  const scopeRef = useRef(scopeFor)
  scopeRef.current = scopeFor
  const titlesRef = useRef(new Map<string, string>())
  const waiting = useRef(false)
  const together = useRef<object | null>(null)
  const seenScope = useRef(scopeKey)
  const dirty = core.ops.length > 0 || core.start.edited === true
  const on = enabled || dirty

  useEffect(() => {
    if (seenScope.current === scopeKey) return
    seenScope.current = scopeKey
    setCore((c) => ({ ...c, edits: c.edits + 1, now: true }))
  }, [scopeKey])

  useEffect(() => {
    if (!on) return
    let live = true
    const send = () => {
      waiting.current = false
      const sent = coreRef.current
      const body: EditPreviewRequest = {
        base_version: sent.start.head,
        ops: sent.ops,
        scope_for: [...scopeRef.current],
      }
      if (sent.start.definition) body.definition = sent.start.definition
      else if (sent.madeOn)
        body.made_on = {
          version: sent.madeOn.version,
          count: Math.min(sent.madeOn.count, sent.ops.length),
        }
      client.previewEdits(id, body).then(
        (preview) => {
          if (!live) return
          for (const [name, title] of stepTitles(preview.definition))
            titlesRef.current.set(name, title)
          const ops = named(sent.ops, preview)
          if (ops !== sent.ops)
            setCore((c) => (c.edits === sent.edits && c.ops === sent.ops ? { ...c, ops } : c))
          setFailure(null)
          setAnswer({ edits: sent.edits, base: sent.start.head, preview, ops })
          setAnswered((count) => count + 1)
        },
        (error: unknown) => {
          if (!live) return
          setFailure({ edits: sent.edits, error })
        },
      )
    }
    if (coreRef.current.now) {
      send()
      return () => {
        live = false
      }
    }
    waiting.current = true
    const timer = window.setTimeout(send, PREVIEW_DELAY_MS)
    return () => {
      live = false
      waiting.current = false
      window.clearTimeout(timer)
    }
  }, [client, id, core.edits, on])

  const apply = useCallback((op: EditOp) => {
    const group = together.current
    setCore((c) => {
      if (group) {
        const unit = c.units[c.units.length - 1]
        const joins = unit !== undefined && unit.key === group
        return {
          ...c,
          ops: [...c.ops, op],
          units: joins
            ? [...c.units.slice(0, -1), { size: unit.size + 1, key: group }]
            : [...c.units, { size: 1, key: group }],
          redo: [],
          edits: c.edits + 1,
          now: false,
          merge: false,
        }
      }
      const last = c.ops[c.ops.length - 1]
      const merged = c.merge && mergeable(last, op)
      return {
        ...c,
        ops: merged ? [...c.ops.slice(0, -1), op] : [...c.ops, op],
        units: merged ? c.units : [...c.units, { size: 1, key: null }],
        redo: [],
        edits: c.edits + 1,
        now: false,
        merge: true,
      }
    })
  }, [])
  const applyTogether = useCallback((run: () => void) => {
    const outer = together.current
    together.current = outer ?? {}
    try {
      run()
    } finally {
      together.current = outer
    }
  }, [])
  const applyGroup = useCallback(
    (ops: readonly EditOp[], key: object, replaces: object | null = null) => {
      if (ops.length === 0) return
      setCore((c) => {
        const kept = replaces ? without(c, replaces) : c
        return {
          ...c,
          ops: [...kept.ops, ...ops],
          units: [...kept.units, { size: ops.length, key }],
          redo: [],
          edits: c.edits + 1,
          now: true,
          merge: false,
          revision: c.revision + 1,
        }
      })
    },
    [],
  )
  const undo = useCallback(() => {
    setCore((c) => {
      const unit = c.units[c.units.length - 1]
      if (!unit) return c
      const at = c.ops.length - unit.size
      return {
        ...c,
        ops: c.ops.slice(0, at),
        units: c.units.slice(0, -1),
        redo: [{ ops: c.ops.slice(at), key: unit.key }, ...c.redo],
        edits: c.edits + 1,
        now: false,
        merge: false,
        revision: c.revision + 1,
      }
    })
  }, [])
  const redo = useCallback(() => {
    setCore((c) => {
      const [next, ...rest] = c.redo
      if (!next) return c
      return {
        ...c,
        ops: [...c.ops, ...next.ops],
        units: [...c.units, { size: next.ops.length, key: next.key }],
        redo: rest,
        edits: c.edits + 1,
        now: false,
        merge: false,
        revision: c.revision + 1,
      }
    })
  }, [])
  const drop = useCallback((conflict: EditConflict) => {
    setCore((c) => {
      const at = c.ops.indexOf(conflict.op)
      if (at < 0) return c
      return {
        ...c,
        ops: c.ops.filter((_, index) => index !== at),
        units: dropAt(c.units, at),
        madeOn:
          c.madeOn && at < c.madeOn.count ? { ...c.madeOn, count: c.madeOn.count - 1 } : c.madeOn,
        edits: c.edits + 1,
        now: true,
        merge: false,
        revision: c.revision + 1,
      }
    })
  }, [])
  const rebase = useCallback((head: number) => {
    setCore((c) => {
      if (head <= c.start.head) return c
      const kept = c.start.definition !== undefined
      return {
        ...c,
        start: kept ? { ...c.start, head } : { head, from: head },
        edits: c.edits + 1,
        now: true,
        merge: false,
        revision: c.revision + 1,
        replayed:
          c.ops.length > 0 || c.start.edited === true
            ? { from: c.replayed?.from ?? c.start.head, to: head }
            : null,
        madeOn:
          !kept && c.ops.length > 0
            ? (c.madeOn ?? { version: c.start.head, count: c.ops.length })
            : c.madeOn,
      }
    })
  }, [])
  const restart = useCallback((next: EditorStart) => {
    setCore((c) => ({
      start: next,
      ops: [],
      units: [],
      redo: [],
      edits: c.edits + 1,
      now: true,
      merge: false,
      revision: c.revision + 1,
      replayed: null,
      madeOn: null,
    }))
  }, [])
  const flush = useCallback(() => {
    if (!waiting.current) return
    setCore((c) => ({ ...c, edits: c.edits + 1, now: true }))
  }, [])
  const retry = useCallback(() => setCore((c) => ({ ...c, edits: c.edits + 1, now: true })), [])
  const dismissReplay = useCallback(() => setCore((c) => ({ ...c, replayed: null })), [])

  const conflicts = useMemo<EditConflict[]>(() => {
    if (!answer) return []
    const titles = titlesRef.current
    return answer.preview.ops.flatMap((result) => {
      const op = answer.ops[result.index]
      if (result.applied || !op) return []
      return [
        {
          op,
          index: result.index,
          title: `${opText(op, titles)} no longer applies`,
          detail: reasonText(result.reason, titles),
        },
      ]
    })
  }, [answer])

  const current = answer !== null && answer.edits === core.edits
  const failed = failure !== null && failure.edits === core.edits
  return {
    base: core.start.head,
    from: core.start.from,
    ops: core.ops,
    preview: answer?.preview ?? null,
    previewBase: answer?.base ?? null,
    answered,
    checking: !current && !failed,
    failure: failed ? failure.error : null,
    revision: core.revision,
    dirty,
    canUndo: core.ops.length > 0,
    canRedo: core.redo.length > 0,
    conflicts,
    replayed: core.replayed,
    titles: titlesRef.current,
    lastGroup: core.units[core.units.length - 1]?.key ?? null,
    apply,
    applyTogether,
    applyGroup,
    undo,
    redo,
    drop,
    rebase,
    restart,
    flush,
    retry,
    dismissReplay,
  }
}
