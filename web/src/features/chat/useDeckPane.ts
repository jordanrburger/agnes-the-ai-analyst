import { useCallback, useRef, useState } from 'react'
import { dismissalKey, type DeckRef, type DeckTarget } from '../../deck-preview/events'
import { smallScreen } from '../../deck-preview/DeckPreviewPane'
import { useLookNext } from '../../patterns'
import type { SidePane } from './useSidePane'
import { saveStamp, type FileRef } from './sessionFiles'

export interface DeckPane {
  target: DeckTarget | null
  revision: number
  retryRevision: number
  open: (file: FileRef, decks: DeckRef[], auto: boolean) => void
  close: () => void
  retry: () => void
  bump: () => void
  switchTo: (deck: DeckRef) => void
}

export const useDeckPane = (chatId: string | null, sidePane: SidePane): DeckPane => {
  const [target, setTarget] = useState<DeckTarget | null>(null)
  const [revision, setRevision] = useState(0)
  const [retryRevision, setRetryRevision] = useState(-1)
  const dismissed = useRef(new Set<string>())
  const opens = useRef(0)
  const lookNext = useLookNext()

  const open = useCallback(
    (file: FileRef, decks: DeckRef[], auto: boolean) => {
      if (!chatId) return
      const next: DeckTarget = {
        chatId,
        path: file.path,
        name: file.name,
        auto,
        version: saveStamp(file),
        decks: decks.some((d) => d.path === file.path)
          ? decks
          : [...decks, { path: file.path, name: file.name, version: saveStamp(file) }],
      }
      if (auto) {
        if (
          (lookNext && !sidePane.isOpen('deck')) ||
          dismissed.current.has(dismissalKey(next)) ||
          smallScreen()
        )
          return
      } else {
        dismissed.current.delete(dismissalKey(next))
      }
      opens.current += 1
      setTarget({ ...next, openId: opens.current })
      setRevision((r) => r + 1)
      sidePane.open('deck')
    },
    [chatId, sidePane, lookNext],
  )

  const close = useCallback(() => {
    setTarget((current) => {
      if (current) dismissed.current.add(dismissalKey(current))
      return null
    })
    sidePane.close('deck')
  }, [sidePane])

  const retry = useCallback(() => {
    setRetryRevision(revision + 1)
    setRevision(revision + 1)
  }, [revision])

  const bump = useCallback(() => setRevision((r) => r + 1), [])

  const switchTo = useCallback((deck: DeckRef) => {
    setTarget((current) =>
      current
        ? { ...current, path: deck.path, name: deck.name, auto: false, version: deck.version }
        : current,
    )
    setRevision((r) => r + 1)
  }, [])

  return {
    target: target && target.chatId === chatId ? target : null,
    revision,
    retryRevision,
    open,
    close,
    retry,
    bump,
    switchTo,
  }
}
