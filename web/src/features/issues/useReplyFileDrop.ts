import { useRef, useState, type ClipboardEvent, type DragEvent, type RefObject } from 'react'

function carriesFiles(data: DataTransfer | null): data is DataTransfer {
  return data !== null && Array.from(data.types).includes('Files')
}

function insideEditor(target: EventTarget): boolean {
  return target instanceof Element && target.closest('[contenteditable="true"]') !== null
}

export function useReplyFileDrop(
  onFiles: (files: File[]) => void,
  dropZone: RefObject<HTMLElement | null>,
) {
  const depth = useRef(0)
  const [dragging, setDragging] = useState(false)

  const settle = () => {
    depth.current = 0
    setDragging(false)
  }

  const handlers = {
    onDragEnter: (event: DragEvent<HTMLElement>) => {
      if (!carriesFiles(event.dataTransfer)) return
      depth.current += 1
      setDragging(true)
    },
    onDragLeave: (event: DragEvent<HTMLElement>) => {
      if (!carriesFiles(event.dataTransfer)) return
      depth.current = Math.max(0, depth.current - 1)
      if (depth.current === 0) setDragging(false)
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
      const files = Array.from(event.dataTransfer.files)
      if (files.length > 0) onFiles(files)
    },
    onDrop: (event: DragEvent<HTMLElement>) => {
      if (insideEditor(event.target)) event.stopPropagation()
    },
    onPasteCapture: (event: ClipboardEvent<HTMLElement>) => {
      const files = event.clipboardData?.files
      if (!files || files.length === 0) return
      event.preventDefault()
      event.stopPropagation()
      onFiles(Array.from(files))
    },
  }

  return { dragging, handlers }
}
