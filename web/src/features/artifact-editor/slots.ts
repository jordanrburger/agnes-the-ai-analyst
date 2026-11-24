import type { AgnesPassage } from '../agnes-panel/panel'
import type { Editor } from '@tiptap/core'
import type { ReactNode } from 'react'
import type { EditorApi } from './api'
import type { EditorMode } from './frontMatter'
import type { EditorSnapshot } from './snapshot'
import type { Node as PmNode } from '@tiptap/pm/model'
import type { EditOperation } from './assistant/blockEdit'
import type { ApplyResult, RangeChange } from './transaction'

export type EditorReadiness = 'ready' | 'saving' | 'conflict' | 'rebasing' | 'recovering' | 'locked'

export interface PanelTab {
  value: string
  label: string
  title?: string
  flag?: string
  fill?: boolean
  body: ReactNode
  footer?: ReactNode
}

export interface EditorSlotContext {
  editor: Editor
  api: EditorApi
  workingCopyId: string
  artifactId: string | null
  getRevision: () => number
  readiness: EditorReadiness
  getReadiness: () => EditorReadiness
  generation: number
  getGeneration: () => number
  onInvalidate: (listener: () => void) => () => void
  openPanel: (tab: string) => void
  frontMatter: string
  getFrontMatter: () => string
  setFrontMatter: (next: string) => boolean
  snapshot: () => EditorSnapshot
  applyRange: (change: RangeChange) => ApplyResult
  insertSlideBreaks: (positions: number[]) => ApplyResult
  insertSummary: (position: number, markdown: string) => ApplyResult
  getMode?: () => EditorMode
  insertDiagram: (position: number, figureHtml: string) => ApplyResult
  insertMarkdown: (position: number, markdown: string) => ApplyResult
  applyEdit: (operations: EditOperation[], expected: PmNode) => ApplyResult
  editHolds: (candidate: PmNode) => boolean
  comments?: EditorCommentLink
  agnes?: EditorAgnesLink
}

export interface EditorAgnesLink {
  brand: string
  busy: boolean
  ask: (question: string, about: AgnesPassage | null) => void
  open: (about: AgnesPassage | null) => void
}

export interface EditorCommentRef {
  author: string | null
  quote: string | null
  body: string
  open: boolean
}

export interface EditorCommentLink {
  get: (id: string) => EditorCommentRef | null
  show: (id: string) => void
  resolve: (id: string) => void
}
