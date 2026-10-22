import { useCallback, useEffect, useRef, useState, type KeyboardEvent, type RefObject } from 'react'

export type RailMenuKey = 'account' | 'help' | 'docs'

const ITEMS = '[role="menuitem"]:not([hidden]), [role="radio"][aria-checked="true"]'

export function useRailMenu(navRef: RefObject<HTMLElement | null>) {
  const [open, setOpen] = useState<RailMenuKey | null>(null)
  const triggers = useRef(new Map<RailMenuKey, HTMLButtonElement | null>())
  const panels = useRef(new Map<RailMenuKey, HTMLDivElement | null>())

  const openRef = useRef(open)
  useEffect(() => {
    openRef.current = open
  }, [open])

  const close = useCallback((restoreFocus: boolean) => {
    const current = openRef.current
    setOpen(null)
    if (current && restoreFocus) triggers.current.get(current)?.focus()
  }, [])

  useEffect(() => {
    if (!open) return
    panels.current.get(open)?.querySelector<HTMLElement>(ITEMS)?.focus()
    const onPointer = (e: PointerEvent) => {
      const root = triggers.current.get(open)?.parentElement
      if (root && !root.contains(e.target as Node)) close(false)
    }
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (e.key === 'Escape') close(true)
    }
    document.addEventListener('pointerdown', onPointer)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('pointerdown', onPointer)
      document.removeEventListener('keydown', onKey)
    }
  }, [open, close])

  useEffect(() => {
    navRef.current?.classList.toggle('rail-menu-open', open !== null)
  }, [open, navRef])

  const menu = (key: RailMenuKey) => ({
    isOpen: open === key,
    rootClass: open === key ? ' is-open' : '',
    trigger: {
      ref: (el: HTMLButtonElement | null) => void triggers.current.set(key, el),
      'aria-expanded': open === key,
      onClick: () => setOpen((current) => (current === key ? null : key)),
    },
    panel: {
      ref: (el: HTMLDivElement | null) => void panels.current.set(key, el),
      hidden: open !== key,
      onKeyDown: (e: KeyboardEvent<HTMLDivElement>) => {
        if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(e.key)) return
        if ((e.target as HTMLElement).closest('[role="radiogroup"]')) return
        const items = Array.from(e.currentTarget.querySelectorAll<HTMLElement>(ITEMS))
        if (!items.length) return
        e.preventDefault()
        const at = items.indexOf(document.activeElement as HTMLElement)
        const next =
          e.key === 'Home'
            ? 0
            : e.key === 'End'
              ? items.length - 1
              : (at + (e.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length
        items[next]?.focus()
      },
    },
    close: () => close(false),
  })

  return { menu, open, setOpen }
}
