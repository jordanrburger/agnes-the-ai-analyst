import { useEffect, useRef } from 'react'
import type { NotificationItem } from './api'
import { PANE_ID } from './InboxPane'
import { hasOpenDialog } from './openDialog'
import type { RowActions } from './rowActions'

const TYPING =
  'input, textarea, select, [contenteditable="true"], [role="textbox"], [role="combobox"], [role="listbox"]'
const OVERLAY = '[role="dialog"], [role="alertdialog"], [role="menu"]'

export interface InboxLeadRow {
  id: string
  href: string
}

export interface InboxKeys {
  order: NotificationItem[]
  lead?: InboxLeadRow[]
  follow?: (href: string) => void
  next?: boolean
  openId: string | undefined
  rows: Map<string, HTMLElement>
  open: (item: NotificationItem, replace?: boolean) => void
  close: () => void
  paused: boolean
  actions: RowActions
  decide?: (item: NotificationItem, decision: 'approve' | 'decline') => boolean
}

export function useInboxKeys({
  order,
  lead = [],
  follow,
  next = false,
  openId,
  rows,
  open,
  close,
  paused,
  actions,
  decide,
}: InboxKeys) {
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
      if (hasOpenDialog()) return
      if (event.key === 'Escape') {
        if (!openId) return
        event.preventDefault()
        close()
        return
      }
      if (target.closest('[data-pane="detail"]')) return
      const idle = target === document.body || target === document.documentElement
      const row = target.closest<HTMLElement>('[data-inbox-row]')
      if (!idle && !row) return
      if (idle && openId && zone.current === 'pane') return
      const decision =
        event.metaKey || event.ctrlKey || event.shiftKey ? null : decisionFor(event.key)
      if (decision && decide && next) {
        const id = row?.dataset.inboxRow ?? cursor.current
        const item = order.find((candidate) => candidate.id === id)
        if (item && decide(item, decision)) {
          event.preventDefault()
          return
        }
      }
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
      const ids = [...lead.map((entry) => entry.id), ...order.map((item) => item.id)]
      const move = moveFor(event, next)
      if (move) {
        if (ids.length === 0) return
        event.preventDefault()
        const from = row?.dataset.inboxRow ?? cursor.current
        const at = ids.indexOf(from ?? '')
        const step = move
        const nextId = at < 0 ? ids[step > 0 ? 0 : ids.length - 1] : ids[at + step]
        if (!nextId) return
        cursor.current = nextId
        rows.get(nextId)?.focus()
        rows.get(nextId)?.scrollIntoView?.({ block: 'nearest' })
        const next = order.find((item) => item.id === nextId)
        if (openId && next) open(next, true)
        return
      }
      const onLead = row !== null && row === target && row.dataset.inboxLead !== undefined
      if (next) {
        if (event.key === 'Enter' && onLead) {
          const entry = lead.find((candidate) => candidate.id === row.dataset.inboxRow)
          if (!entry || !follow) return
          event.preventDefault()
          cursor.current = entry.id
          follow(entry.href)
        }
        return
      }
      if (event.key === 'Enter' && (idle || onLead)) {
        const id = onLead ? row.dataset.inboxRow : (cursor.current ?? ids[0])
        const entry = lead.find((candidate) => candidate.id === id)
        if (entry) {
          if (!follow) return
          event.preventDefault()
          cursor.current = entry.id
          follow(entry.href)
          return
        }
        if (!idle) return
        const item = order.find((candidate) => candidate.id === id) ?? order[0]
        if (!item) return
        event.preventDefault()
        cursor.current = item.id
        open(item)
      }
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [order, lead, follow, next, openId, rows, open, close, paused, actions, decide])
}

function moveFor(event: KeyboardEvent, next: boolean): 1 | -1 | null {
  if (event.key === 'ArrowDown') return 1
  if (event.key === 'ArrowUp') return -1
  if (!next || event.metaKey || event.ctrlKey || event.shiftKey) return null
  if (event.key === 'j') return 1
  if (event.key === 'k') return -1
  return null
}

type Shortcut = 'toggle' | 'open' | 'remove' | 'copy'

function actionFor(key: string): Shortcut | null {
  if (key === 'u' || key === 'U') return 'toggle'
  if (key === 'o' || key === 'O') return 'open'
  if (key === 'Delete' || key === 'Backspace') return 'remove'
  return null
}

function decisionFor(key: string): 'approve' | 'decline' | null {
  if (key === 'a') return 'approve'
  if (key === 'd') return 'decline'
  return null
}
