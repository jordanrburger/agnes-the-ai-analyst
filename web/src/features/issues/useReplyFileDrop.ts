import { useRef, useState, type ClipboardEvent, type DragEvent, type RefObject } from 'react'

function carriesFiles(data: DataTransfer | null): data is DataTransfer {
  return data !== null && Array.from(data.types).includes('Files')
}

function isEditable(target: EventTarget): boolean {
  return (
    target instanceof Element &&
    target.closest('[contenteditable="true"], textarea, input:not([type="file"])') !== null
  )
}

function droppedFiles(data: DataTransfer): File[] {
  const items = Array.from(data.items ?? [])
  if (items.length === 0) return Array.from(data.files)
  return items
    .filter((item) => item.kind === 'file' && item.webkitGetAsEntry?.()?.isDirectory !== true)
    .map((item) => item.getAsFile())
    .filter((file): file is File => file !== null)
}

function pastedFiles(data: DataTransfer | null): File[] {
  if (!data || Array.from(data.types).includes('text/plain')) return []
  return Array.from(data.files)
}

export function useReplyFileDrop(
  onFiles: (files: File[]) => void,
  dropZone: RefObject<HTMLElement | null>,
) {
  const entered = useRef<EventTarget[]>([])
  const [dragging, setDragging] = useState(false)

  const settle = () => {
    entered.current = []
    setDragging(false)
  }

  const form = {
    onDragEnter: (event: DragEvent<HTMLElement>) => {
      if (!carriesFiles(event.dataTransfer)) return
      entered.current = [...entered.current, event.target]
      setDragging(true)
    },
    onDragLeave: (event: DragEvent<HTMLElement>) => {
      if (!carriesFiles(event.dataTransfer)) return
      const root = event.currentTarget
      entered.current = entered.current.filter(
        (target) => target !== event.target && root.contains(target as Node),
      )
      if (entered.current.length === 0) setDragging(false)
    },
    onDragOverCapture: (event: DragEvent<HTMLElement>) => {
      if (!carriesFiles(event.dataTransfer)) return
      event.preventDefault()
      event.dataTransfer.dropEffect = 'copy'
    },
    onDropCapture: (event: DragEvent<HTMLElement>) => {
      if (!carriesFiles(event.dataTransfer)) return
      settle()
      if (dropZone.current?.contains(event.target as Node)) return
      event.preventDefault()
      event.stopPropagation()
      const files = droppedFiles(event.dataTransfer)
      if (files.length > 0) onFiles(files)
    },
    onPasteCapture: (event: ClipboardEvent<HTMLElement>) => {
      const files = pastedFiles(event.clipboardData)
      if (files.length === 0) return
      event.preventDefault()
      event.stopPropagation()
      onFiles(files)
    },
  }

  const sheet = {
    onDragOver: (event: DragEvent<HTMLElement>) => {
      if (carriesFiles(event.dataTransfer)) event.preventDefault()
    },
    onDrop: (event: DragEvent<HTMLElement>) => {
      if (carriesFiles(event.dataTransfer)) event.preventDefault()
      else if (isEditable(event.target)) event.stopPropagation()
    },
  }

  return { dragging, form, sheet }
}
