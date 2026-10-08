import { useEffect, useRef } from 'react'
import type { NotificationItem } from './api'
import { PANE_ID } from './InboxPane'
import type { RowActions } from './rowActions'

const TYPING =
  'input, textarea, select, [contenteditable="true"], [role="textbox"], [role="combobox"], [role="listbox"]'
const OVERLAY = '[role="dialog"], [role="alertdialog"], [role="menu"]'

export interface InboxKeys {
  order: NotificationItem[]
  openId: string | undefined
  rows: Map<string, HTMLAnchorElement>
  open: (item: NotificationItem, replace?: boolean) => void
  close: () => void
  paused: boolean
  actions: RowActions
}

export function useInboxKeys({ order, openId, rows, open, close, paused, actions }: InboxKeys) {
  const zone = useRef<'list' | 'pane' | null>(null)
  useEffect(() => {
    const track = (event: Event) => {
      const target = event.target instanceof Element ? event.target : null
      if (target?.closest('[data-pane="detail"]')) zone.current = 'pane'
      else if (target?.closest('[data-pane="list"]')) zone.current = 'list'
    }
    document.addEventListener('pointerdown', track, true)
    document.addEventListener('focusin', track, true)
    return () => {
      document.removeEventListener('pointerdown', track, true)
      document.removeEventListener('focusin', track, true)
    }
  }, [])

  const cursor = useRef<string | undefined>(openId)
  useEffect(() => {
    if (openId) cursor.current = openId
  }, [openId])

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.altKey) return
      const copy = (event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'c'
      if ((event.metaKey || event.ctrlKey) && !copy) return
      if (copy && window.getSelection()?.toString()) return
      const target = event.target instanceof HTMLElement ? event.target : document.body
      if (paused || target.closest(TYPING) || target.closest(OVERLAY)) return
      if (document.querySelector('[role="dialog"], [role="alertdialog"]')) return
      if (event.key === 'Escape') {
        if (!openId) return
        event.preventDefault()
        close()
        return
      }
      if (target.closest('[data-pane="detail"]') || target.closest('[role="tablist"]')) return
      const idle = target === document.body || target === document.documentElement
      const row = target.closest<HTMLElement>('[data-inbox-row]')
      if (!idle && !row) return
      if (idle && openId && zone.current === 'pane') return
      const shortcut = copy ? 'copy' : event.metaKey || event.ctrlKey ? null : actionFor(event.key)
      if (shortcut) {
        const id = row?.dataset.inboxRow ?? cursor.current ?? openId
        const item = order.find((candidate) => candidate.id === id)
        if (!item) return
        if (shortcut === 'remove' && !actions.canRemove) return
        event.preventDefault()
        if (shortcut === 'toggle') actions.toggleRead(item)
        else if (shortcut === 'open') actions.openFull(item)
        else if (shortcut === 'copy') actions.copyLink(item)
        else actions.remove(item)
        return
      }
      if (event.key === 'ArrowRight' && row && openId) {
        const pane = document.getElementById(PANE_ID)
        if (!pane) return
        event.preventDefault()
        pane.focus()
        return
      }
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        if (order.length === 0) return
        event.preventDefault()
        const from = row?.dataset.inboxRow ?? cursor.current
        const at = order.findIndex((item) => item.id === from)
        const step = event.key === 'ArrowDown' ? 1 : -1
        const next = at < 0 ? order[step > 0 ? 0 : order.length - 1] : order[at + step]
        if (!next) return
        cursor.current = next.id
        rows.get(next.id)?.focus()
        rows.get(next.id)?.scrollIntoView?.({ block: 'nearest' })
        if (openId) open(next, true)
        return
      }
      if (event.key === 'Enter' && idle) {
        const item = order.find((candidate) => candidate.id === cursor.current) ?? order[0]
        if (!item) return
        event.preventDefault()
        cursor.current = item.id
        open(item)
      }
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [order, openId, rows, open, close, paused, actions])
}

type Shortcut = 'toggle' | 'open' | 'remove' | 'copy'

function actionFor(key: string): Shortcut | null {
  if (key === 'u' || key === 'U') return 'toggle'
  if (key === 'o' || key === 'O') return 'open'
  if (key === 'Delete' || key === 'Backspace') return 'remove'
  return null
}
