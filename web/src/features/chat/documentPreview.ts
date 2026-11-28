import type { FoundDocument } from './foundDocuments'

export interface DocumentPreview {
  open: (document: FoundDocument, anchor: string) => void
  current: string | null
}

export const previewId = (anchor: string, document: FoundDocument) => `${anchor}/${document.key}`
