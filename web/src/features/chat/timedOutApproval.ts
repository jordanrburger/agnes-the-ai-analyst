import { approvalView } from './approvalView'
import type { ApprovalCard, DecisionCard, MessagePart, ToolPart } from './model'

export const TIMED_OUT_LABEL = 'No answer in time'
export const TIMED_OUT_MESSAGE = 'Not done: nobody gave the OK in time.'
export const ASK_AGAIN_LABEL = 'Ask again'
export const ASK_AGAIN_WAITS = 'Available once the current answer is finished'

export interface TimedOutApproval {
  key: string
  title: string
}

const lowerFirst = (text: string) => text.charAt(0).toLowerCase() + text.slice(1)

export const askAgainMessage = (title: string) =>
  `Please try again now: ${lowerFirst(title)}. The earlier request timed out before I could answer, so show me a new approval card.`

export const timedOutTitle = (card: ApprovalCard, brand: string) =>
  approvalView(card, brand).question.replace(/\?$/, '')

const cardOfPart = (part: ToolPart): ApprovalCard => ({
  kind: 'approval',
  requestId: part.tool_use_id,
  tool: part.tool,
  command: JSON.stringify(part.args),
  plan: typeof part.args.plan === 'string' ? part.args.plan : '',
  preview: undefined,
  toolUseId: part.tool_use_id,
  decision: 'timeout',
  sending: false,
})

const decidedToolIds = (
  parts: readonly MessagePart[],
  decisions: Readonly<Record<string, DecisionCard>>,
) =>
  new Set(
    parts.flatMap((part) => {
      const card = part.type === 'decision' ? decisions[part.requestId] : undefined
      return card?.kind === 'approval' ? [card.toolUseId ?? card.requestId] : []
    }),
  )

export const timedOutFromHistory = (
  parts: readonly MessagePart[],
  decisions: Readonly<Record<string, DecisionCard>>,
  brand: string,
): TimedOutApproval[] => {
  const decided = decidedToolIds(parts, decisions)
  return parts.flatMap((part) =>
    part.type === 'tool' && part.approval === 'timeout' && !decided.has(part.tool_use_id)
      ? [
          {
            key: `timed-out-${part.tool_use_id}`,
            title: part.approvalAction || timedOutTitle(cardOfPart(part), brand),
          },
        ]
      : [],
  )
}
