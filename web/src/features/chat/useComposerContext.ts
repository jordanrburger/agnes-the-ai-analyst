import { useCallback, useRef, useState } from 'react'
import type { SelectionWire } from './contextSelection'
import {
  discardContext,
  EMPTY_CONTEXT,
  restoreContext,
  type ComposerContext,
  type RunReference,
} from './composerContext'

export const useComposerContext = () => {
  const [context, setContext] = useState<ComposerContext>(EMPTY_CONTEXT)
  const ref = useRef(context)

  const commit = useCallback((next: ComposerContext) => {
    ref.current = next
    setContext(next)
  }, [])

  const setSelection = useCallback(
    (selection: SelectionWire | null) => commit({ ...ref.current, selection }),
    [commit],
  )

  const setRun = useCallback(
    (run: RunReference | null) => commit({ ...ref.current, run }),
    [commit],
  )

  const take = useCallback(
    (withSelection: boolean): ComposerContext => {
      const taken = {
        selection: withSelection ? ref.current.selection : null,
        run: ref.current.run,
      }
      commit({
        selection: withSelection ? null : ref.current.selection,
        run: null,
      })
      return taken
    },
    [commit],
  )

  const restore = useCallback(
    (taken: ComposerContext) => commit(restoreContext(ref.current, taken)),
    [commit],
  )

  const discard = useCallback(
    (taken: ComposerContext) => commit(discardContext(ref.current, taken)),
    [commit],
  )

  return { ...context, setSelection, setRun, take, restore, discard }
}

export type ComposerContextState = ReturnType<typeof useComposerContext>
