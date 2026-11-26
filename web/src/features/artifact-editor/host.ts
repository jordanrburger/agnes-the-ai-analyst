import type { ReactNode } from 'react'
import type { OverflowMenuItem } from '../../patterns'
import type { AgnesPassage } from '../agnes-panel/panel'
import type { SaveStatus } from './autosave'
import type { QuoteSelector } from './highlight'

export interface EditorHost {
  embedded: true
  agnesHeld: boolean
  agnesBusy?: boolean
  commentsOpen?: boolean
  changes?: string | null
  onHandle: (handle: EditorHandle | null) => void
  onAgnes?: (prompt: string | null, passage: AgnesPassage | null) => void
  onComments?: () => void
  onLeave?: (reason: 'discarded' | 'fallback') => void
  onExit?: (scrollTop: number) => void
  onPublished?: (version: number | null) => void
}

export interface EditorCaret extends QuoteSelector {
  edge?: 'start' | 'end'
  key?: string
  format?: 'bold' | 'italic' | 'select'
  scrollTop?: number
}

export interface EditorHandle {
  status: SaveStatus
  revision: () => number
  flush: () => Promise<boolean>
  reload: (marks?: boolean) => Promise<void>
  publish: () => void
  discard: () => void
  rebase: () => void
  commentsBody: ReactNode
  classicBody: ReactNode | null
  menu: OverflowMenuItem[]
}

export interface EmbedCopy {
  artifact_id?: string | null
  page_id?: string | null
  parent_working_copy_id?: string | null
  draft_pages?: readonly unknown[] | null
}

export interface EmbedSwitches {
  artifact_agnes_panel?: boolean
}

export function embedsInViewer(
  copy: EmbedCopy,
  switches: EmbedSwitches | null | undefined,
): boolean {
  return (
    switches?.artifact_agnes_panel === true &&
    !!copy.artifact_id &&
    !copy.page_id &&
    !copy.parent_working_copy_id &&
    (copy.draft_pages?.length ?? 0) === 0
  )
}
