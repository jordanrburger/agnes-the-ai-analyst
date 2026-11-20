import { computersAvailable } from '../computers/api'
import { HandRequestStep, isHandRequestTool } from '../computers/HandRequestStep'
import type { ToolPart } from './model'
import { inlineAgentOutputOn } from './inlineAgentOutput'
import { ProgressLine } from './ProgressLine'
import { StepGroup } from './StepGroup'

export const StepRun = (props: {
  parts: readonly ToolPart[]
  live: boolean
  recovered: boolean
  failed?: boolean
}) => {
  const handsOn = computersAvailable()
  const hands = handsOn ? props.parts.filter((part) => isHandRequestTool(part.tool)) : []
  const rest = handsOn ? props.parts.filter((part) => !isHandRequestTool(part.tool)) : props.parts
  const group =
    rest.length === 0 ? null : inlineAgentOutputOn() ? (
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
