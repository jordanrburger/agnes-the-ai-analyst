import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type MouseEvent,
  type RefObject,
} from 'react'

export type RailMenuKey = 'account' | 'help' | 'chats'

const ITEMS = '[role="menuitem"]:not([hidden]), [role="menuitemradio"][aria-checked="true"]'
const FIRST: Partial<Record<RailMenuKey, string>> = {
  chats: '.cloud-chat-list-link, [data-chats-flyout-all]',
}

export function useRailMenu(navRef: RefObject<HTMLElement | null>, location: string) {
  const [open, setOpen] = useState<RailMenuKey | null>(null)
  const [openedAt, setOpenedAt] = useState(location)
  if (openedAt !== location) {
    setOpenedAt(location)
    setOpen(null)
  }
  const triggers = useRef(new Map<RailMenuKey, HTMLElement | null>())
  const panels = useRef(new Map<RailMenuKey, HTMLDivElement | null>())
  const roots = useRef(new Map<RailMenuKey, HTMLElement | null>())

  const openRef = useRef(open)
  const openedByPointer = useRef(false)
  useEffect(() => {
    openRef.current = open
  }, [open])

  const close = useCallback((restoreFocus: boolean) => {
    const current = openRef.current
    setOpen(null)
    const trigger = current && restoreFocus ? triggers.current.get(current) : null
    if (!trigger) return
    if (!openedByPointer.current) {
      trigger.focus()
      return
    }
    trigger.setAttribute('data-quiet-focus', '')
    trigger.addEventListener('blur', () => trigger.removeAttribute('data-quiet-focus'), {
      once: true,
    })
    trigger.focus({ focusVisible: false } as FocusOptions)
  }, [])

  useEffect(() => {
    if (!open) return
    const first = Array.from(
      panels.current.get(open)?.querySelectorAll<HTMLElement>(FIRST[open] ?? ITEMS) ?? [],
    ).find((el) => el.getClientRects().length > 0)
    first?.focus()
    const frame =
      first && document.activeElement !== first ? requestAnimationFrame(() => first.focus()) : 0
    const onPointer = (e: PointerEvent) => {
      const target = e.target as Node
      const inside = [triggers.current.get(open)?.parentElement, roots.current.get(open)].some(
        (root) => root?.contains(target),
      )
      if (!inside) close(false)
    }
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (e.key === 'Escape') close(true)
    }
    document.addEventListener('pointerdown', onPointer)
    document.addEventListener('keydown', onKey)
    return () => {
      cancelAnimationFrame(frame)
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
      ref: (el: HTMLElement | null) => void triggers.current.set(key, el),
      'aria-expanded': open === key,
      onClick: (e: MouseEvent) => {
        openedByPointer.current = e.detail > 0
        setOpen((current) => (current === key ? null : key))
      },
    },
    panel: {
      ref: (el: HTMLDivElement | null) => void panels.current.set(key, el),
      hidden: open !== key,
      onKeyDown: (e: KeyboardEvent<HTMLDivElement>) => {
        if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(e.key)) return
        if ((e.target as HTMLElement).closest('[role="menu"] [role="group"]')) return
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
    root: (el: HTMLElement | null) => void roots.current.set(key, el),
    close: () => close(false),
  })

  const openFromCode = useCallback((key: RailMenuKey | null) => {
    openedByPointer.current = false
    setOpen(key)
  }, [])

  return { menu, open, setOpen: openFromCode }
}
