import { useCallback, useState } from 'react'
import { StateView } from '../../patterns'
import { FramedPage } from '../notifications/FramedPage'
import { designerChatSrc, isWorkflowSignal, savedVersionOf } from './designer'

const IGNORE = () => undefined

export interface DesignerQuestion {
  text: string
  seq: number
}

export function DesignerChat({
  artifactId,
  ask,
  onChange,
  onSaved,
}: {
  artifactId: string
  ask?: DesignerQuestion | null
  onChange: () => void
  onSaved?: (version: number) => void
}) {
  const [unavailable, setUnavailable] = useState(false)
  const onMessage = useCallback(
    (message: Record<string, unknown>) => {
      if (!isWorkflowSignal(message, artifactId)) return
      const version = savedVersionOf(message, artifactId)
      if (version !== null) onSaved?.(version)
      onChange()
    },
    [artifactId, onChange, onSaved],
  )
  if (unavailable) {
    return <StateView state="failed" message="The designer chat could not be opened here." />
  }
  return (
    <FramedPage
      key={`${artifactId}:${ask?.seq ?? 0}`}
      src={designerChatSrc(artifactId, ask?.text)}
      title="Workflow designer chat"
      onLocation={IGNORE}
      onEscape={IGNORE}
      onUnavailable={() => setUnavailable(true)}
      onMessage={onMessage}
    />
  )
}
