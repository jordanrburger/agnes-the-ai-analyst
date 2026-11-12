import { useCallback, useRef, useState } from 'react'
import type { SelectionWire } from './contextSelection'
import {
  aboutFor,
  discardContext,
  EMPTY_CONTEXT,
  restoreContext,
  type ComposerContext,
  type HomeAbout,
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

  const setAbout = useCallback(
    (about: HomeAbout | null) => commit({ ...ref.current, about }),
    [commit],
  )

  const take = useCallback(
    (withSelection: boolean, text = ''): ComposerContext => {
      const about = aboutFor(ref.current, text)
      const taken = {
        selection: withSelection ? ref.current.selection : null,
        run: ref.current.run,
        about,
      }
      commit({
        selection: withSelection ? null : ref.current.selection,
        run: null,
        about: about ? null : ref.current.about,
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

  return { ...context, setSelection, setRun, setAbout, take, restore, discard }
}

export type ComposerContextState = ReturnType<typeof useComposerContext>
