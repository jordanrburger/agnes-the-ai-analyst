import { useCallback, useEffect, useRef, useState } from 'react'
import { previewId } from './documentPreview'
import type { FoundDocument } from './foundDocuments'
import type { SidePane } from './useSidePane'

export interface DocumentPane {
  document: FoundDocument | null
  id: string | null
  open: (document: FoundDocument, anchor: string) => void
  close: () => void
}

interface Shown {
  document: FoundDocument
  id: string
}

export const previewable = (document: FoundDocument) =>
  document.collectionId !== '' && document.fileId !== ''

export const useDocumentPane = (sidePane: SidePane, chatId: string | null): DocumentPane => {
  const [shown, setShown] = useState<Shown | null>(null)
  const returnTo = useRef<HTMLElement | null>(null)
  const active = sidePane.isOpen('document')
  const nothingOpen = sidePane.active === null
  const closePane = sidePane.close

  useEffect(() => {
    if (active) return
    setShown(null)
    const row = returnTo.current
    returnTo.current = null
    if (nothingOpen && row?.isConnected) row.focus()
  }, [active, nothingOpen])

  useEffect(() => {
    setShown(null)
    closePane('document')
  }, [chatId, closePane])

  const open = useCallback(
    (next: FoundDocument, anchor: string) => {
      const id = previewId(anchor, next)
      if (active && shown?.id === id) {
        setShown(null)
        sidePane.close('document')
        return
      }
      if (!active && document.activeElement instanceof HTMLElement)
        returnTo.current = document.activeElement
      setShown({ document: next, id })
      sidePane.open('document')
    },
    [active, shown, sidePane],
  )

  const close = useCallback(() => {
    setShown(null)
    sidePane.close('document')
  }, [sidePane])

  return {
    document: active ? (shown?.document ?? null) : null,
    id: active ? (shown?.id ?? null) : null,
    open,
    close,
  }
}
