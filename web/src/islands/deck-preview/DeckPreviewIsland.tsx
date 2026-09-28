import { useEffect, useRef, useState } from 'react'
import type { DeckApi } from './api'
import { DeckPreviewPane } from './DeckPreviewPane'
import {
  CLOSE,
  OPEN,
  SESSION_OPEN,
  SIDE_PANEL_OPEN,
  TENANT,
  TURN_END,
  asDeckTarget,
  type DeckTarget,
} from './events'
import { useDeck } from './useDeck'

export function DeckPreviewIsland({ mount, api }: { mount: HTMLElement; api: DeckApi }) {
  const [target, setTarget] = useState<DeckTarget | null>(null)
  const [revision, setRevision] = useState(0)
  const dismissed = useRef(new Set<string>())
  const returnFocus = useRef<HTMLElement | null>(null)
  const deck = useDeck(api, target, revision)

  useEffect(() => {
    const onOpen = (e: Event) => {
      const next = asDeckTarget((e as CustomEvent).detail)
      if (!next) return
      if (next.auto && dismissed.current.has(next.chatId)) return
      if (!next.auto) dismissed.current.delete(next.chatId)
      returnFocus.current =
        document.activeElement instanceof HTMLElement ? document.activeElement : null
      setTarget(next)
      // An explicit open is a fresh query: the file may have changed since the
      // pane last showed it, and a new query key fetches without the old key.
      setRevision((r) => r + 1)
      document.dispatchEvent(new CustomEvent(SIDE_PANEL_OPEN, { detail: TENANT }))
    }
    const onClose = () => setTarget(null)
    const onTenant = (e: Event) => {
      if ((e as CustomEvent).detail !== TENANT) setTarget(null)
    }
    const onSession = (e: Event) => {
      const chatId = ((e as CustomEvent).detail as { chatId?: string } | null)?.chatId
      setTarget((t) => (t && t.chatId !== chatId ? null : t))
    }
    const onTurnEnd = () => setRevision((r) => r + 1)
    document.addEventListener(OPEN, onOpen)
    document.addEventListener(CLOSE, onClose)
    document.addEventListener(SIDE_PANEL_OPEN, onTenant)
    document.addEventListener(SESSION_OPEN, onSession)
    document.addEventListener(TURN_END, onTurnEnd)
    // The host falls back to its text modal until it sees this (ADR-FE-7
    // rule 4), so it goes up only once the listeners above can hear it.
    mount.dataset.ready = '1'
    return () => {
      delete mount.dataset.ready
      document.removeEventListener(OPEN, onOpen)
      document.removeEventListener(CLOSE, onClose)
      document.removeEventListener(SIDE_PANEL_OPEN, onTenant)
      document.removeEventListener(SESSION_OPEN, onSession)
      document.removeEventListener(TURN_END, onTurnEnd)
    }
  }, [mount])

  useEffect(() => {
    const shell = mount.closest('.cloud-chat-shell')
    mount.hidden = target === null
    if (target) shell?.classList.add('has-preview-pane')
    // The data-app pane shares the class; only drop it when that pane is gone too.
    else if (!shell?.querySelector('.cloud-chat-preview-pane'))
      shell?.classList.remove('has-preview-pane')
  }, [target, mount])

  const close = () => {
    if (target) dismissed.current.add(target.chatId)
    setTarget(null)
    returnFocus.current?.focus()
  }

  if (!target) return null
  return (
    <DeckPreviewPane
      target={target}
      deck={deck.data}
      error={deck.error}
      onClose={close}
      // A new revision fetches without the old key, so the server re-reads the
      // file and renders it again if the cache dropped it.
      onSlideMissing={() => setRevision((r) => r + 1)}
    />
  )
}
