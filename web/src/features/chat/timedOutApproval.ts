import { approvalView } from './approvalView'
import type { ApprovalCard, DecisionCard, MessagePart, ToolPart } from './model'

export const ASK_AGAIN_LABEL = 'Try again'
export const ASK_AGAIN_WAITS = 'Available once the current answer is finished'

export interface TimedOutApproval {
  key: string
  title: string
}

const lowerFirst = (text: string) => text.charAt(0).toLowerCase() + text.slice(1)

export const timedOutCopy = (title: string) =>
  `Not done: ${lowerFirst(title)}. The request expired before anyone answered it.`

export const QUESTION_ASK_AGAIN_LABEL = 'Ask me again'

export const timedOutQuestionCopy = (brand: string) =>
  `You didn't answer in time, so ${brand} stopped here.`

export const askAgainQuestionMessage = (questions: readonly string[]) =>
  `Please ask me again: ${questions.join(' ')}`

export const askAgainMessage = (title: string) =>
  `Please try again now: ${lowerFirst(title)}. The earlier request expired before I could answer, so show me a new approval card.`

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

export interface ExpiredQuestion {
  key: string
  questions: string[]
}

const QUESTION_TOOL = /(^|__)AskUserQuestion$/

const askedQuestions = (args: ToolPart['args']): string[] => {
  const list: unknown = args.questions
  return Array.isArray(list)
    ? list.flatMap((item: unknown) =>
        typeof item === 'object' &&
        item !== null &&
        'question' in item &&
        typeof item.question === 'string'
          ? [item.question]
          : [],
      )
    : []
}

export const expiredQuestionsFromHistory = (
  parts: readonly MessagePart[],
  decisions: Readonly<Record<string, DecisionCard>>,
): ExpiredQuestion[] =>
  parts.flatMap((part) => {
    if (part.type !== 'tool' || !QUESTION_TOOL.test(part.tool)) return []
    if (part.state !== 'output-error' || decisions[part.tool_use_id]) return []
    const questions = askedQuestions(part.args)
    return questions.length > 0 ? [{ key: `expired-${part.tool_use_id}`, questions }] : []
  })
