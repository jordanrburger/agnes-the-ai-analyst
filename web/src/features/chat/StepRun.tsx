import { ChatProcess } from '../../patterns'
import { computersAvailable } from '../computers/api'
import { HandRequestStep, isHandRequestTool, type HandAsker } from '../computers/HandRequestStep'
import type { ToolPart } from './model'
import { ProgressLine } from './ProgressLine'
import { semanticWarnings, sentToCard } from './toolText'

export const notedParts = (parts: readonly ToolPart[]): readonly ToolPart[] =>
  parts.filter((part) => !isHandRequestTool(part.tool) && !sentToCard(part.result)).at(-1)
    ?.state === 'output-error'
    ? parts
    : parts.filter((part) => semanticWarnings(part.result))

export const StepRun = (props: {
  parts: readonly ToolPart[]
  live: boolean
  recovered: boolean
  failed?: boolean
  quietDocumentErrors?: boolean
  chatId?: string
  asker?: HandAsker
  latest?: boolean
}) => {
  const handsOn = computersAvailable()
  const hands = handsOn ? props.parts.filter((part) => isHandRequestTool(part.tool)) : []
  const rest = handsOn ? props.parts.filter((part) => !isHandRequestTool(part.tool)) : props.parts
  const noted = props.live ? [] : notedParts(rest)
  const group = noted.length === 0 ? null : <ProgressLine {...props} parts={noted} />
  if (hands.length === 0) return group ? <ChatProcess>{group}</ChatProcess> : null
  return (
    <ChatProcess>
      {group}
      {hands.map((part) => (
        <HandRequestStep
          key={part.tool_use_id}
          args={part.args}
          result={part.result}
          follow={{ sessionId: props.chatId, agentId: props.asker?.seed }}
          asker={props.asker}
          latest={props.latest}
        />
      ))}
    </ChatProcess>
  )
}
