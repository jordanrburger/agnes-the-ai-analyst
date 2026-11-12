import { Tooltip } from '@keboola/design'
import { useState } from 'react'
import { Note } from '../../patterns/Note'
import { isToolsNoteDismissed, rememberToolsNoteDismissed, toolsSummary } from './toolsSummary'
import type { ToolsSnapshot } from './useChatSession'

export const ToolsNote = ({
  chatId,
  snapshot,
  isDefaultAgent,
}: {
  chatId: string
  snapshot: ToolsSnapshot | null
  isDefaultAgent: boolean
}) => {
  const [dismissed, setDismissed] = useState(() => isToolsNoteDismissed(chatId))
  const summary = dismissed ? null : toolsSummary(snapshot, isDefaultAgent)
  if (!summary) return null
  return (
    <Note
      tone="warn"
      action={summary.link ?? undefined}
      dismissLabel="Dismiss the tool warning"
      onDismiss={() => {
        rememberToolsNoteDismissed(chatId)
        setDismissed(true)
      }}
    >
      <Tooltip tooltip={summary.details} triggerAsChild={false}>
        {summary.text}
      </Tooltip>
    </Note>
  )
}
