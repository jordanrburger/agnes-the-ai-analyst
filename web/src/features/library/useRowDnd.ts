import { useState, type DragEvent, type HTMLAttributes } from 'react'
import { dragOf, dropKind, type Drag } from './drag'
import type { Dialog } from './addMenu'
import type { Entry } from './types'

export const rowId = (key: string) => `lib-row-${key}`

export interface RowDndArgs {
  uploadTargets: readonly Entry[]
  lookup: (key: string | undefined) => Entry | undefined
  moveFile: (fileId: string, sourceId: string, target: Entry) => Promise<boolean>
  openDialog: (dialog: Dialog) => void
}

export function useRowDnd({ uploadTargets, lookup, moveFile, openDialog }: RowDndArgs) {
  const [drag, setDrag] = useState<Drag | null>(null)
  const [dropKey, setDropKey] = useState<string | null>(null)

  const leave = (entry: Entry) => (event: DragEvent<HTMLElement>) => {
    const next = event.relatedTarget
    if (next instanceof Node && event.currentTarget.contains(next)) return
    setDropKey((current) => (current === entry.key ? null : current))
  }

  const rowProps = (entry: Entry): HTMLAttributes<HTMLElement> => {
    const source = dragOf(entry)
    const kind = dropKind(drag, entry)
    const props: HTMLAttributes<HTMLElement> & { id: string } = { id: rowId(entry.key) }
    if (source) {
      props.draggable = true
      props.onDragStart = (event: DragEvent<HTMLElement>) => {
        event.dataTransfer.setData('text/plain', source.fileId)
        event.dataTransfer.effectAllowed = 'move'
        setDrag(source)
      }
      props.onDragEnd = () => {
        setDrag(null)
        setDropKey(null)
      }
    }
    if (drag && kind) {
      props.onDragOver = (event: DragEvent<HTMLElement>) => {
        event.preventDefault()
        event.dataTransfer.dropEffect = 'move'
        setDropKey(entry.key)
      }
      props.onDragLeave = leave(entry)
      props.onDrop = (event: DragEvent<HTMLElement>) => {
        event.preventDefault()
        const dragged = lookup(drag.key)
        setDrag(null)
        setDropKey(null)
        if (!dragged) return
        if (kind === 'move') void moveFile(drag.fileId, drag.sourceId, entry)
        else openDialog({ type: 'pair', seeds: [entry, dragged] })
      }
    }
    if (!drag) {
      const uploadable = uploadTargets.some((f) => f.key === entry.key)
      props.onDragOver = (event: DragEvent<HTMLElement>) => {
        if (!event.dataTransfer.types.includes('Files')) return
        event.preventDefault()
        event.dataTransfer.dropEffect = uploadable ? 'copy' : 'none'
        if (uploadable) setDropKey(entry.key)
      }
      props.onDragLeave = leave(entry)
      props.onDrop = (event: DragEvent<HTMLElement>) => {
        if (!event.dataTransfer.types.includes('Files')) return
        event.preventDefault()
        setDropKey(null)
        const files = [...event.dataTransfer.files]
        if (uploadable && files.length > 0) openDialog({ type: 'upload', files, target: entry.id })
      }
    }
    return props
  }
  return { rowProps, dropKey }
}
