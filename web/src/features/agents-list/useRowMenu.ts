import { useState, type MouseEvent } from 'react'
import type { OverflowMenuItem } from '../../patterns'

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
  return { items, open, setOpen, onContextMenu }
}
