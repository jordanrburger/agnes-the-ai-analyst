import type { ToolPart } from './model'
import { inlineAgentOutputOn } from './inlineAgentOutput'
import { ProgressLine } from './ProgressLine'
import { StepGroup } from './StepGroup'

export const StepRun = (props: {
  parts: readonly ToolPart[]
  live: boolean
  recovered: boolean
}) => (inlineAgentOutputOn() ? <ProgressLine {...props} /> : <StepGroup {...props} />)
