import { Tooltip } from '@keboola/design'
import { useState } from 'react'
import { Note } from '../../patterns/Note'
import { isToolsNoteDismissed, rememberToolsNoteDismissed, toolsSummary } from './toolsSummary'
import type { ToolsSnapshot } from './useChatSession'

export const ToolsNote = ({
  snapshot,
  isDefaultAgent,
  onConnect,
}: {
  snapshot: ToolsSnapshot | null
  isDefaultAgent: boolean
  onConnect?: (sourceId: string, fallbackHref: string) => void
}) => {
  const summary = toolsSummary(snapshot, isDefaultAgent)
  const [dismissed, setDismissed] = useState(false)
  if (!summary || dismissed || isToolsNoteDismissed(summary)) return null
  const { link, connectSource } = summary
  const action =
    link && connectSource && onConnect
      ? { label: link.label, onClick: () => onConnect(connectSource, link.href) }
      : (link ?? undefined)
  return (
    <Note
      tone="warn"
      action={action}
      dismissLabel="Dismiss the tool warning"
      onDismiss={() => {
        if (summary.agent) rememberToolsNoteDismissed(summary)
        setDismissed(true)
      }}
    >
      <Tooltip tooltip={summary.details} triggerAsChild={false}>
        {summary.text}
      </Tooltip>
    </Note>
  )
}
