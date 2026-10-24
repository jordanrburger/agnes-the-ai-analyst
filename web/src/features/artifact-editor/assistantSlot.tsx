import type { AnyExtension } from '@tiptap/core'
import { useRouteContext } from '@tanstack/react-router'
import { SparklesIcon } from '@keboola/design/icons'
import { useEffect, type ReactNode } from 'react'
import { IconButton } from '../../patterns'
import { AssistantPanel } from './assistant/AssistantPanel'
import { AssistantTarget } from './assistant/proposal'
import { storeFor } from './assistant/store'
import type { EditorSlotContext, PanelTab } from './slots'

export const ASSISTANT_TAB = 'agnes'

function useAssistantSettings(): { enabled: boolean; configured: boolean } {
  const settings = useRouteContext({ from: '__root__' }).bootstrap.artifacts?.editor_assistant
  return { enabled: settings?.enabled === true, configured: settings?.configured === true }
}

export function useAssistantTab(context: EditorSlotContext | null): PanelTab | null {
  const { enabled, configured } = useAssistantSettings()
  const editor = context?.editor ?? null
  const subscribe = context?.onInvalidate
  useEffect(() => {
    if (!enabled || !editor || !subscribe) return undefined
    return subscribe(() =>
      storeFor(editor).drop(
        editor,
        'The document was restored, rebased or reloaded, so the proposal was dropped. Select the text and ask again.',
      ),
    )
  }, [enabled, editor, subscribe])
  if (!enabled || !context) return null
  return {
    value: ASSISTANT_TAB,
    label: 'Agnes',
    title: 'Ask Agnes',
    body: <AssistantPanel context={context} configured={configured} />,
  }
}

export function assistantExtensions(): AnyExtension[] {
  return [AssistantTarget]
}

export function AssistantBubbleAction({ context }: { context: EditorSlotContext }): ReactNode {
  const { enabled, configured } = useAssistantSettings()
  if (!enabled || !configured) return null
  return (
    <IconButton
      label="Ask Agnes"
      variant="invisible"
      size="icon-sm"
      onMouseDown={(event) => event.preventDefault()}
      onClick={() => context.openPanel(ASSISTANT_TAB)}
    >
      <SparklesIcon aria-hidden size={16} />
    </IconButton>
  )
}
