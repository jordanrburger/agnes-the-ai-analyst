import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useRef, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { dataAppCodeApi, type CodeFileChange, type CommitOp } from './api'
import { CODE_KEY_ROOT } from './keys'
import { currentBrand } from '../../brand'

export interface TurnChange {
  start: string
  end: string
  files: CodeFileChange[]
}

export interface UndoResult {
  restored: string[]
  skipped: string[]
}

const pathsOf = (file: CodeFileChange): string[] => [
  file.path,
  ...(file.old_path && file.old_path !== file.path ? [file.old_path] : []),
]

export function useTurnChanges({
  api,
  slug,
  turnInFlight,
}: {
  api: ApiClient
  slug: string
  turnInFlight: boolean
}) {
  const client = useMemo(() => dataAppCodeApi(api), [api])
  const queryClient = useQueryClient()
  const [last, setLast] = useState<TurnChange | null>(null)
  const [kept, setKept] = useState<string[]>([])
  const running = useRef(false)
  const start = useRef<Promise<string | null> | null>(null)
  const alive = useRef(true)

  useEffect(() => {
    alive.current = true
    return () => {
      alive.current = false
    }
  }, [])

  useEffect(() => {
    if (turnInFlight && !running.current) {
      running.current = true
      setLast(null)
      setKept([])
      start.current = client.tree(slug, {}).then(
        (tree) => tree.sha,
        () => null,
      )
      return
    }
    if (turnInFlight || !running.current) return
    running.current = false
    const began = start.current
    start.current = null
    void (async () => {
      try {
        const from = await began
        const end = (await client.tree(slug, {})).sha
        void queryClient.invalidateQueries({ queryKey: CODE_KEY_ROOT(slug) })
        if (!from || from === end) return
        const { files } = await client.changes(slug, { base: from, head: end })
        if (alive.current && files.length > 0) setLast({ start: from, end, files })
      } catch {
        return
      }
    })()
  }, [turnInFlight, client, slug, queryClient])

  const undoMutation = useMutation({
    mutationFn: async (turn: TurnChange): Promise<UndoResult> => {
      const head = (await client.tree(slug, {})).sha
      const after =
        head === turn.end ? [] : (await client.changes(slug, { base: turn.end, head })).files
      const touched = new Set(after.flatMap(pathsOf))
      const restored: string[] = []
      const skipped: string[] = []
      for (const file of turn.files) {
        const paths = pathsOf(file)
        if (paths.some((path) => touched.has(path))) skipped.push(file.path)
        else restored.push(...paths)
      }
      const ops: CommitOp[] = [...new Set(restored)].map((path) => ({
        op: 'restore',
        path,
        from: turn.start,
      }))
      if (ops.length > 0) await client.commit(slug, { base: head, message: null, ops }, {})
      return { restored: [...new Set(restored)], skipped }
    },
    onSuccess: async (result) => {
      setLast(null)
      setKept(result.skipped)
      await queryClient.invalidateQueries({ queryKey: CODE_KEY_ROOT(slug) })
    },
    meta: {
      success: (result: unknown) =>
        (result as UndoResult).restored.length > 0
          ? `Undid ${currentBrand().full}'s last turn`
          : `Kept every file: they changed after ${currentBrand().full}'s turn`,
    },
  })

  return {
    last,
    kept,
    undoing: undoMutation.isPending,
    undo: async (): Promise<UndoResult> => {
      if (!last) return { restored: [], skipped: [] }
      return undoMutation.mutateAsync(last)
    },
  }
}

export type TurnChanges = ReturnType<typeof useTurnChanges>
