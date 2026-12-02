export type BadAnswerReason = 'wrong_number' | 'wrong_data' | 'misread_question' | 'hard_to_read'

export const BAD_ANSWER_REASONS: readonly { id: BadAnswerReason; label: string }[] = [
  { id: 'wrong_number', label: 'The number is wrong' },
  { id: 'wrong_data', label: 'It used the wrong data' },
  { id: 'misread_question', label: 'It misread my question' },
  { id: 'hard_to_read', label: 'It is hard to read' },
]

export const TELL_ADMINS_DIGIT = BAD_ANSWER_REASONS.length + 1

export interface BadAnswer {
  reasons: readonly BadAnswerReason[]
  comment: string
  tellAdmins: boolean
  fix: boolean
}

export type SendBadAnswer = (turnId: string, question: string, detail: BadAnswer) => Promise<void>

const reasonLabels = (reasons: readonly BadAnswerReason[]) =>
  BAD_ANSWER_REASONS.filter((reason) => reasons.includes(reason.id)).map((reason) =>
    reason.label.toLowerCase(),
  )

const whatWasWrong = ({ reasons, comment }: Pick<BadAnswer, 'reasons' | 'comment'>) =>
  [...reasonLabels(reasons), comment.trim()].filter((part) => part !== '').join('; ')

export const fixRequest = (detail: Pick<BadAnswer, 'reasons' | 'comment'>) => {
  const wrong = whatWasWrong(detail)
  return wrong
    ? `Your last answer was wrong: ${wrong}. Please fix it.`
    : 'Your last answer was wrong. Please fix it.'
}

const FIX_REQUEST = /^Your last answer was wrong(?:: [\s\S]+)?\. Please fix it\.$/

export const isFixRequest = (text: string): boolean => FIX_REQUEST.test(text)

export const COMMENT_MAX = 2000

const QUESTION_MAX = 4000

export const adminReport = (
  detail: Pick<BadAnswer, 'reasons' | 'comment'>,
  where: { chatId: string; turnId: string },
) => {
  const wrong = whatWasWrong(detail)
  const said = wrong
    ? `Marked as a bad answer in chat: ${wrong}.`
    : 'Marked as a bad answer in chat.'
  return `${said} Conversation ${where.chatId}, turn ${where.turnId}.`.slice(0, QUESTION_MAX)
}

export const reportedQuestion = (question: string) =>
  (question.trim() || 'A question asked in chat without text, such as an attachment only').slice(
    0,
    QUESTION_MAX,
  )

export const toggledReason = (reasons: readonly BadAnswerReason[], reason: BadAnswerReason) =>
  reasons.includes(reason) ? reasons.filter((other) => other !== reason) : [...reasons, reason]
