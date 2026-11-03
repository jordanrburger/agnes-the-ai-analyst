import { GripVerticalIcon } from '@keboola/design/icons'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { AppLink } from './AppLink'
import { OverflowMenu, type OverflowMenuItem } from './OverflowMenu'
import './ReorderList.css'

export interface ReorderItem {
  id: string
  title: string
  href?: string
  icon?: ReactNode
  /** A control or quiet text at the row's end, before ⋯ (a group field). */
  end?: ReactNode
  menu?: OverflowMenuItem[]
}

export interface ReorderListProps {
  label: string
  items: ReorderItem[]
  /** Moves the item `id` from `from` to `to` (indexes as drawn; `to - from` is the step). Omit to show
      the list without reordering. */
  onMove?: (from: number, to: number, id: string) => void
  empty?: ReactNode
}

export function ReorderList({ label, items, onMove, empty }: ReorderListProps) {
  const [dragging, setDragging] = useState<number | null>(null)
  const [over, setOver] = useState<number | null>(null)
  const [moved, setMoved] = useState<{ id: string; position: number } | null>(null)
  const list = useRef<HTMLUListElement>(null)
  const refocus = useRef<string | null>(null)
  useEffect(() => {
    const target = refocus.current
    if (!target) return
    const handle = list.current?.querySelector<HTMLElement>(
      `[data-reorder-id="${CSS.escape(target)}"] .reorder-list__handle`,
    )
    if (handle && document.activeElement !== handle) handle.focus()
    refocus.current = null
  }, [items])
  const shift = (from: number, to: number) => {
    const item = items[from]
    if (!item || !onMove) return
    setMoved({ id: item.id, position: to + 1 })
    if (list.current?.contains(document.activeElement)) refocus.current = item.id
    onMove(from, to, item.id)
  }
  if (items.length === 0) return empty ? <p className="reorder-list__empty">{empty}</p> : null
  const moveMenu = (index: number): OverflowMenuItem[] =>
    onMove
      ? [
          ...(index > 0 ? [{ label: 'Move up', onSelect: () => shift(index, index - 1) }] : []),
          ...(index < items.length - 1
            ? [{ label: 'Move down', onSelect: () => shift(index, index + 1) }]
            : []),
        ]
      : []
  return (
    <>
      <ul className="reorder-list" aria-label={label} ref={list}>
        {items.map((item, index) => {
          const menu = [...moveMenu(index), ...(item.menu ?? [])]
          return (
            <li
              key={item.id}
              className="reorder-list__row"
              data-reorder-id={item.id}
              draggable={!!onMove}
              onDragStart={(event) => {
                if (!onMove) return
                event.dataTransfer.effectAllowed = 'move'
                event.dataTransfer.setData('text/plain', item.id)
                setDragging(index)
              }}
              onDragEnd={() => {
                setDragging(null)
                setOver(null)
              }}
              data-dragging={dragging === index || undefined}
              data-over={
                over === index && dragging !== null && dragging !== index ? true : undefined
              }
              onDragOver={(event) => {
                if (dragging === null) return
                event.preventDefault()
                setOver(index)
              }}
              onDrop={(event) => {
                event.preventDefault()
                if (dragging !== null && dragging !== index) shift(dragging, index)
                setDragging(null)
                setOver(null)
              }}
            >
              {onMove && (
                <button
                  type="button"
                  className="reorder-list__handle"
                  aria-label={`Move ${item.title}. Alt and the arrow keys move it.`}
                  onKeyDown={(event) => {
                    if (!event.altKey) return
                    if (event.key === 'ArrowUp' && index > 0) {
                      event.preventDefault()
                      shift(index, index - 1)
                    } else if (event.key === 'ArrowDown' && index < items.length - 1) {
                      event.preventDefault()
                      shift(index, index + 1)
                    }
                  }}
                >
                  <GripVerticalIcon aria-hidden size={14} />
                </button>
              )}
              <span className="reorder-list__title">
                {item.icon}
                {item.href ? (
                  <AppLink href={item.href} title={item.title}>
                    {item.title}
                  </AppLink>
                ) : (
                  <span title={item.title}>{item.title}</span>
                )}
              </span>
              {item.end && <span className="reorder-list__end">{item.end}</span>}
              {menu.length > 0 && (
                <OverflowMenu
                  label={`Actions for ${item.title}`}
                  items={menu}
                  variant="invisible"
                />
              )}
            </li>
          )
        })}
      </ul>
      <span className="tw:sr-only" role="status" aria-live="polite">
        {moved ? `Moved to position ${moved.position} of ${items.length}.` : ''}
      </span>
    </>
  )
}
