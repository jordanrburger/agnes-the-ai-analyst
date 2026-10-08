import { useEffect, useRef } from 'react'
import type { NotificationItem } from './api'
import { PANE_ID } from './InboxPane'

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
}

export function useInboxKeys({ order, openId, rows, open, close, paused }: InboxKeys) {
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
      if (event.defaultPrevented || event.metaKey || event.ctrlKey || event.altKey) return
      const target = event.target instanceof HTMLElement ? event.target : document.body
      if (paused || target.closest(TYPING) || target.closest(OVERLAY)) return
      if (document.querySelector('[role="dialog"], [role="alertdialog"]')) return
      if (event.key === 'Escape') {
        if (!openId) return
        event.preventDefault()
        close()
        return
      }
      if (target.closest('[data-pane="detail"]') || target.closest('[role="radiogroup"]')) return
      const idle = target === document.body || target === document.documentElement
      const row = target.closest<HTMLElement>('[data-inbox-row]')
      if (!idle && !row) return
      if (idle && openId && zone.current === 'pane') return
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
  }, [order, openId, rows, open, close, paused])
}
