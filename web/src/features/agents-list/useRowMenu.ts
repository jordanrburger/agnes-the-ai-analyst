import { useState, type KeyboardEvent, type MouseEvent } from 'react'
import type { OverflowMenuItem } from '../../patterns'

export const ROW_MENU_KEYS = 'Shift+F10 ContextMenu'

export function useRowMenu(menu: OverflowMenuItem[]) {
  const [open, setOpen] = useState(false)
  const items = menu.map((item) => ({
    ...item,
    onSelect: () => {
      setOpen(false)
      item.onSelect?.()
    },
  }))
  const onContextMenu = (event: MouseEvent<HTMLDivElement>) => {
    if (items.length === 0) return
    event.preventDefault()
    setOpen(true)
  }
  const onKeyDown = (event: KeyboardEvent<HTMLElement>) => {
    if (items.length === 0) return
    if (event.key !== 'ContextMenu' && !(event.shiftKey && event.key === 'F10')) return
    event.preventDefault()
    setOpen(true)
  }
  return { items, open, setOpen, onContextMenu, onKeyDown }
}
