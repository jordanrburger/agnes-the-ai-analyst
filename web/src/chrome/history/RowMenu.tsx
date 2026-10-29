import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'

export interface RowAction {
  id: 'pin' | 'rename' | 'archive'
  label: string
  run: () => unknown
}

const ITEM_SVG: Record<RowAction['id'], ReactNode> = {
  pin: (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M12 17v5" />
      <path d="M9 10.8a2 2 0 0 1-1.1 1.8l-1.8.9A2 2 0 0 0 5 15.2V16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-.8a2 2 0 0 0-1.1-1.7l-1.8-.9A2 2 0 0 1 15 10.8V7a1 1 0 0 1 1-1 2 2 0 0 0 0-4H8a2 2 0 0 0 0 4 1 1 0 0 1 1 1z" />
    </svg>
  ),
  rename: (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M12 20h9M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z" />
    </svg>
  ),
  archive: (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M4 8h16M5 8v11a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V8M4 8V5a1 1 0 0 1 1-1h14a1 1 0 0 1 1 1v3M10 13h4" />
    </svg>
  ),
}

interface Open {
  trigger: HTMLButtonElement
  actions: RowAction[]
}

const isShown = (el: Element | null | undefined): el is HTMLElement =>
  !!el && el.isConnected && el.getClientRects().length > 0

function returnFocus(from: HTMLButtonElement) {
  const active = document.activeElement
  if (active && active !== document.body) return
  const sid = from.dataset.sessionId
  const twin = Array.from(
    document.querySelectorAll<HTMLButtonElement>('.rail .chat-rowmenu-btn'),
  ).find((b) => b.dataset.sessionId === sid && isShown(b))
  const heading = document.getElementById('rail-chats-toggle')
  const target = [
    isShown(from) ? from : null,
    twin,
    heading && heading.tabIndex >= 0 && isShown(heading) ? heading : null,
  ].find(Boolean)
  target?.focus()
}

export function useRowMenu() {
  const [open, setOpen] = useState<Open | null>(null)
  const panelRef = useRef<HTMLDivElement>(null)
  const openRef = useRef(open)
  useEffect(() => {
    openRef.current = open
  })

  const close = useCallback((restoreFocus: boolean) => {
    const current = openRef.current
    if (!current) return
    current.trigger.setAttribute('aria-expanded', 'false')
    setOpen(null)
    if (restoreFocus && current.trigger.isConnected) current.trigger.focus()
  }, [])

  const toggle = useCallback(
    (trigger: HTMLButtonElement, actions: RowAction[]) => {
      if (openRef.current?.trigger === trigger) {
        close(true)
        return
      }
      close(false)
      trigger.setAttribute('aria-expanded', 'true')
      setOpen({ trigger, actions })
    },
    [close],
  )

  useLayoutEffect(() => {
    const el = panelRef.current
    if (!open || !el) return
    const r = open.trigger.getBoundingClientRect()
    const w = el.offsetWidth
    const h = el.offsetHeight
    const below = r.bottom + 6
    const flip = below + h > window.innerHeight - 8 && r.top - h - 6 > 8
    el.style.top = `${flip ? r.top - h - 6 : below}px`
    el.style.left = `${Math.max(8, Math.min(r.right - w, window.innerWidth - w - 8))}px`
    el.querySelector<HTMLElement>('.chat-rowmenu__item')?.focus()
  }, [open])

  useEffect(() => {
    if (!open) return
    const onClick = (e: MouseEvent) => {
      const target = e.target as Node
      if (panelRef.current?.contains(target) || open.trigger.contains(target)) return
      close(false)
    }
    const onDismiss = () => close(false)
    const onKey = (e: KeyboardEvent) => {
      const items = Array.from(
        panelRef.current?.querySelectorAll<HTMLElement>('.chat-rowmenu__item') ?? [],
      )
      if (e.key === 'Escape') {
        e.preventDefault()
        e.stopPropagation()
        close(true)
        return
      }
      if (!items.length) return
      const at = items.indexOf(document.activeElement as HTMLElement)
      let next: number | null = null
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        const step = e.key === 'ArrowDown' ? 1 : -1
        next = (at + step + items.length) % items.length
      } else if (e.key === 'Home') next = 0
      else if (e.key === 'End') next = items.length - 1
      if (next === null) return
      e.preventDefault()
      items[next]?.focus()
    }
    document.addEventListener('click', onClick)
    window.addEventListener('scroll', onDismiss, true)
    window.addEventListener('resize', onDismiss)
    window.addEventListener('keydown', onKey, true)
    return () => {
      document.removeEventListener('click', onClick)
      window.removeEventListener('scroll', onDismiss, true)
      window.removeEventListener('resize', onDismiss)
      window.removeEventListener('keydown', onKey, true)
    }
  }, [open, close])

  const panel = open
    ? createPortal(
        <div className="chat-rowmenu" role="menu" ref={panelRef}>
          {open.actions.map((action) => (
            <button
              key={action.id}
              type="button"
              className="chat-rowmenu__item"
              role="menuitem"
              data-action={action.id}
              onClick={(e) => {
                e.preventDefault()
                e.stopPropagation()
                const from = open.trigger
                close(false)
                void Promise.resolve(action.run())
                  .catch(() => undefined)
                  .then(() => returnFocus(from))
              }}
            >
              {ITEM_SVG[action.id]}
              <span className="chat-rowmenu__label">{action.label}</span>
            </button>
          ))}
        </div>,
        document.body,
      )
    : null

  return { toggle, close, panel }
}

export function RowMenuTrigger({
  sessionId,
  label,
  actions,
  onToggle,
}: {
  sessionId: string
  label: string
  actions: () => RowAction[]
  onToggle: (trigger: HTMLButtonElement, actions: RowAction[]) => void
}) {
  return (
    <button
      type="button"
      className="chat-rowmenu-btn"
      aria-haspopup="menu"
      aria-expanded="false"
      data-tip="More actions"
      data-session-id={sessionId}
      aria-label={`More actions for ${label}`}
      onClick={(e) => {
        e.preventDefault()
        e.stopPropagation()
        onToggle(e.currentTarget, actions())
      }}
    >
      <svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
        <circle cx="12" cy="5" r="1.6" />
        <circle cx="12" cy="12" r="1.6" />
        <circle cx="12" cy="19" r="1.6" />
      </svg>
    </button>
  )
}
