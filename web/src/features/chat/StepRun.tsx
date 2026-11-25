import { ChatProcess } from '../../patterns'
import { computersAvailable } from '../computers/api'
import { HandRequestStep, isHandRequestTool } from '../computers/HandRequestStep'
import type { ToolPart } from './model'
import { inlineAgentOutputOn } from './inlineAgentOutput'
import { ProgressLine } from './ProgressLine'
import { StepGroup } from './StepGroup'
import { semanticWarnings } from './toolText'
import { textingStyleOn } from './textingStyle'

const notedParts = (parts: readonly ToolPart[]): readonly ToolPart[] =>
  parts.filter((part) => !isHandRequestTool(part.tool)).at(-1)?.state === 'output-error'
    ? parts
    : parts.filter((part) => semanticWarnings(part.result))

export const StepRun = (props: {
  parts: readonly ToolPart[]
  live: boolean
  recovered: boolean
  failed?: boolean
  quietDocumentErrors?: boolean
}) => {
  const texting = textingStyleOn()
  const handsOn = computersAvailable()
  const hands = handsOn ? props.parts.filter((part) => isHandRequestTool(part.tool)) : []
  const rest = handsOn ? props.parts.filter((part) => !isHandRequestTool(part.tool)) : props.parts
  const noted = texting && !props.live ? notedParts(rest) : []
  const group = texting ? (
    noted.length === 0 ? null : (
      <ProgressLine {...props} parts={noted} />
    )
  ) : rest.length === 0 ? null : inlineAgentOutputOn() ? (
    <ProgressLine {...props} parts={rest} />
  ) : (
    <StepGroup parts={rest} live={props.live} recovered={props.recovered} failed={props.failed} />
  )
  if (hands.length === 0) return group ? <ChatProcess>{group}</ChatProcess> : null
  return (
    <ChatProcess>
      {group}
      {hands.map((part) => (
        <HandRequestStep key={part.tool_use_id} args={part.args} />
      ))}
    </ChatProcess>
  )
}
