import type { QuestionAnswers, QuestionOption, QuestionStep } from '@keboola/design'
import type { QuestionDecision, QuestionSpec } from './model'

const RECOMMENDED = /\s*\(recommended\)\s*$/i

export const shownLabel = (label: string) => label.replace(RECOMMENDED, '') || label

export const QUESTION_RECORD: Readonly<Record<QuestionDecision, string>> = {
  answered: 'Answered',
  dismissed: 'Skipped',
  timeout: 'Timed out',
  cancelled: 'Not answered',
  unattended: 'Nobody could answer',
}

export const questionTitle = (brand: string, count: number, settled: boolean) =>
  settled
    ? count === 1
      ? `${brand} asked a question`
      : `${brand} asked ${count} questions`
    : count === 1
      ? `${brand} has a question`
      : `${brand} has ${count} questions`

const optionsOf = (spec: QuestionSpec): QuestionOption[] =>
  spec.options.map((option, index) => ({
    id: String(index),
    label: shownLabel(option.label),
    description: option.description,
    preview: option.preview,
    badge: shownLabel(option.label) !== option.label ? 'Recommended' : undefined,
  }))

export const questionSteps = (specs: readonly QuestionSpec[]): QuestionStep[] =>
  specs.map((spec) => ({
    question: spec.question,
    header: spec.header,
    multiSelect: spec.multiSelect,
    options: optionsOf(spec),
    showCustomAnswer: true,
    customAnswerPlaceholder: 'Type your own answer…',
  }))

export const answersFrom = (
  specs: readonly QuestionSpec[],
  answers: QuestionAnswers,
): Record<string, string> =>
  Object.fromEntries(
    specs.flatMap((spec, index) => {
      const step = index + 1
      const labels = (answers.selections[step] ?? []).flatMap((id) => {
        const label = spec.options[Number(id)]?.label
        return label ? [label] : []
      })
      const typed = (answers.customAnswers[step] ?? '').trim()
      const answer = (typed ? [...labels, typed] : labels).join(', ')
      return answer ? [[spec.question, answer]] : []
    }),
  )
