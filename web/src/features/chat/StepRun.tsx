import { HandRequestStep, isHandRequestTool } from '../computers/HandRequestStep'
import type { ToolPart } from './model'
import { inlineAgentOutputOn } from './inlineAgentOutput'
import { ProgressLine } from './ProgressLine'
import { StepGroup } from './StepGroup'
import { semanticWarnings } from './toolText'
import { textingStyleOn } from './textingStyle'

const needsNote = (parts: readonly ToolPart[]) =>
  parts.at(-1)?.state === 'output-error' || parts.some((part) => semanticWarnings(part.result))

export const StepRun = (props: {
  parts: readonly ToolPart[]
  live: boolean
  recovered: boolean
  failed?: boolean
}) => {
  const texting = textingStyleOn()
  const hands = props.parts.filter((part) => isHandRequestTool(part.tool))
  const rest = props.parts.filter((part) => !isHandRequestTool(part.tool))
  const group =
    rest.length === 0 || (texting && (props.live || !needsNote(rest))) ? null : texting ||
      inlineAgentOutputOn() ? (
      <ProgressLine {...props} parts={rest} />
    ) : (
      <StepGroup {...props} parts={rest} />
    )
  if (hands.length === 0) return group
  return (
    <>
      {group}
      {hands.map((part) => (
        <HandRequestStep key={part.tool_use_id} args={part.args} />
      ))}
    </>
  )
}
