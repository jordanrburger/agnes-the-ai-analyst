import type { AnyExtension } from '@tiptap/core'
import type { ReactNode } from 'react'
import type { EditorSlotContext, PanelTab } from './slots'

export function useAssistantTab(_context: EditorSlotContext | null): PanelTab | null {
  return null
}

export function assistantExtensions(): AnyExtension[] {
  return []
}

export function AssistantBubbleAction(_props: { context: EditorSlotContext }): ReactNode {
  return null
}
