import { MessageBubble, ThinkingIndicator } from '@keboola/design'
import { useEffect, useState } from 'react'
import { ProseBlock } from '../../patterns/ProseView'
import { activityTrail, phaseLabel } from './previewCopy'
import type { PreviewState } from './previewSession'

export const SLOW_HINT = 'still working — the first start on an instance is the slow one'
const SLOW_AFTER_MS = 8000

const joined = (...parts: string[]) => parts.filter(Boolean).join(' · ')

function useSlow(active: boolean, phase: PreviewState['phase']) {
  const [slow, setSlow] = useState(false)
  useEffect(() => {
    setSlow(false)
    if (!active) return
    const timer = window.setTimeout(() => setSlow(true), SLOW_AFTER_MS)
    return () => window.clearTimeout(timer)
  }, [active, phase])
  return slow
}

export function PreviewBusyRow({ state, parked }: { state: PreviewState; parked: boolean }) {
  const streamed = state.stream.trim()
  const label = phaseLabel(state.phase)
  const trail = activityTrail(state.ran)
  const running = state.phase?.kind === 'tool' || state.phase?.kind === 'tool_input' ? label : ''
  const slow = useSlow(!streamed && !parked, state.phase)
  if (streamed)
    return (
      <MessageBubble
        variant="assistant"
        footer={!parked && joined(running, trail) ? joined(running, trail) : undefined}
      >
        <ProseBlock source={state.stream} />
      </MessageBubble>
    )
  if (parked) return null
  return (
    <div className="tw:flex tw:flex-col tw:gap-1">
      <ThinkingIndicator label={joined(label, trail)} />
      {slow && <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{SLOW_HINT}</p>}
    </div>
  )
}

