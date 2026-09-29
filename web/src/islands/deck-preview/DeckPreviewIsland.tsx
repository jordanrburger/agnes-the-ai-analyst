import { useEffect, useRef, useState } from 'react'
import type { DeckApi } from './api'
import { DeckPreviewPane, smallScreen } from './DeckPreviewPane'
import {
  CLOSE,
  DECK_LIST,
  OPEN,
  SESSION_OPEN,
  SHOWN,
  SIDE_PANEL_OPEN,
  TENANT,
  TURN_END,
  asDeckList,
  asDeckTarget,
  dismissalKey,
  type DeckRef,
  type DeckTarget,
} from './events'
import { useDeck } from './useDeck'

export function DeckPreviewIsland({ mount, api }: { mount: HTMLElement; api: DeckApi }) {
  const [target, setTarget] = useState<DeckTarget | null>(null)
  const [revision, setRevision] = useState(0)
  // The revision a "Try again" started: only its first fetch asks the server
  // to forget the failure.
  const [retryRevision, setRetryRevision] = useState(-1)
  const dismissed = useRef(new Set<string>())
  const opens = useRef(0)
  const returnFocus = useRef<HTMLElement | null>(null)
  const deck = useDeck(api, target, revision, revision === retryRevision)

  useEffect(() => {
    const onOpen = (e: Event) => {
      const next = asDeckTarget((e as CustomEvent).detail)
      if (!next) return
      if (next.auto) {
        // Closing a deck says "not this one", not "no decks in this chat": a
        // different deck, or a new save of this one, still opens by itself.
        if (dismissed.current.has(dismissalKey(next))) return
        // On a phone the pane is a full-screen sheet: opening by itself would
        // cover the answer the reader is about to read.
        if (smallScreen()) return
      } else {
        dismissed.current.delete(dismissalKey(next))
      }
      returnFocus.current =
        document.activeElement instanceof HTMLElement ? document.activeElement : null
      opens.current += 1
      setTarget({ ...next, openId: opens.current })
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
    const onDeckList = (e: Event) => {
      const list = asDeckList((e as CustomEvent).detail)
      if (!list) return
      setTarget((t) => (t && t.chatId === list.chatId ? { ...t, decks: list.decks } : t))
    }
    document.addEventListener(OPEN, onOpen)
    document.addEventListener(DECK_LIST, onDeckList)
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
      document.removeEventListener(DECK_LIST, onDeckList)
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

  // Tell the page which deck is on screen, so its chip can say so.
  const shownChat = target?.chatId
  const shownPath = target?.path
  useEffect(() => {
    const detail = shownChat && shownPath ? { chatId: shownChat, path: shownPath } : null
    document.dispatchEvent(new CustomEvent(SHOWN, { detail }))
  }, [shownChat, shownPath])

  const close = () => {
    if (target) dismissed.current.add(dismissalKey(target))
    setTarget(null)
    returnFocus.current?.focus()
  }
  const retry = () => {
    setRetryRevision(revision + 1)
    setRevision(revision + 1)
  }
  const switchTo = (next: DeckRef) => {
    setTarget((t) =>
      t ? { ...t, path: next.path, name: next.name, auto: false, version: next.version } : t,
    )
    setRevision((r) => r + 1)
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
      onRetry={retry}
      onSwitch={switchTo}
    />
  )
}
