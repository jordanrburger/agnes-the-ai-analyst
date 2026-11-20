import type { ReactNode } from 'react'
import type { OverflowMenuItem } from '../../patterns'
import type { AgnesPassage } from '../agnes-panel/panel'
import type { SaveStatus } from './autosave'

export interface EditorHost {
  embedded: true
  agnesHeld: boolean
  agnesBusy?: boolean
  commentsOpen?: boolean
  onHandle: (handle: EditorHandle | null) => void
  onAgnes?: (prompt: string | null, passage: AgnesPassage | null) => void
  onComments?: () => void
  onLeave?: (reason: 'discarded' | 'fallback') => void
  onPublished?: () => void
}

export interface EditorHandle {
  status: SaveStatus
  title: string
  canDiscard: boolean
  history: { canUndo: boolean; canRedo: boolean; lockedReason?: string }
  revision: () => number
  flush: () => Promise<boolean>
  reload: () => Promise<void>
  publish: () => void
  discard: () => void
  rebase: () => void
  undo: () => void
  redo: () => void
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
