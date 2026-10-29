import { useCallback, useState } from 'react'
import { StateView } from '../../patterns'
import { FramedPage } from '../notifications/FramedPage'
import { designerChatSrc, isWorkflowSignal } from './designer'

const IGNORE = () => undefined

export function DesignerChat({
  artifactId,
  onChange,
}: {
  artifactId: string
  onChange: () => void
}) {
  const [unavailable, setUnavailable] = useState(false)
  const onMessage = useCallback(
    (message: Record<string, unknown>) => {
      if (isWorkflowSignal(message, artifactId)) onChange()
    },
    [artifactId, onChange],
  )
  if (unavailable) {
    return <StateView state="failed" message="The designer chat could not be opened here." />
  }
  return (
    <FramedPage
      key={artifactId}
      src={designerChatSrc(artifactId)}
      title="Workflow designer chat"
      onLocation={IGNORE}
      onEscape={IGNORE}
      onUnavailable={() => setUnavailable(true)}
      onMessage={onMessage}
    />
  )
}
