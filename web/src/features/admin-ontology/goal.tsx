import { Button } from '@keboola/design'
import { ListRow, StateView } from '../../patterns'
import type { FormPageSection } from '../../patterns/FormPage'
import { toast } from '../../patterns/toast'
import type { StepDeps } from './deps'
import { EXAMPLE_QUESTIONS } from './model'
import { errorDetail } from './status'

const QUESTION_LIMIT = 20

function addQuestion(deps: StepDeps, question: string) {
  return deps.write((draft) => {
    const current = draft.questions ?? []
    return { questions: current.includes(question) ? current : [...current, question] }
  })
}

async function reported(action: Promise<unknown>) {
  try {
    await action
  } catch (error) {
    toast(errorDetail(error, 'Could not save the question'), 'error')
  }
}

export function goalSections(deps: StepDeps): FormPageSection[] {
  const questions = deps.draft.questions ?? []
  const full = questions.length >= QUESTION_LIMIT
  return [
    {
      id: 'goal-questions',
      title: '1. Goal: what should people be able to ask?',
      description:
        'Write the questions this ontology has to answer. They decide which types are worth having, and you check the test result against them in step 5. Saved to the draft, free of charge.',
      intro: questions.length ? (
        <div role="list" aria-label="Saved questions">
          {questions.map((question) => (
            <div role="listitem" key={question}>
              <ListRow
                interactive={false}
                title={question}
                action={
                  <Button
                    type="button"
                    variant="invisible"
                    size="small"
                    aria-label={`Remove question: ${question}`}
                    onClick={() =>
                      void reported(
                        deps.write((draft) => ({
                          questions: (draft.questions ?? []).filter((item) => item !== question),
                        })),
                      )
                    }
                  >
                    Remove
                  </Button>
                }
              />
            </div>
          ))}
        </div>
      ) : (
        <StateView
          state="empty"
          message="No question yet. Add your own or pick an example below."
        />
      ),
      fields: [
        {
          kind: 'text',
          name: 'question',
          label: 'Your own question',
          maxLength: 300,
          placeholder: 'e.g. Who owns the billing service?',
        },
      ],
      values: { question: '' },
      revision: String(questions.length),
      submitLabel: 'Add question',
      submitDisabled: full,
      onSubmit: async (values) => {
        const question = String(values.question ?? '').trim()
        if (!question) throw new Error('Write a question first.')
        await addQuestion(deps, question)
      },
    },
    {
      id: 'goal-examples',
      title: 'Example questions',
      body: () => (
        <div role="list" aria-label="Example questions">
          {EXAMPLE_QUESTIONS.map((question) => {
            const added = questions.includes(question)
            return (
              <div role="listitem" key={question}>
                <ListRow
                  interactive={false}
                  title={question}
                  action={
                    <Button
                      type="button"
                      variant="secondary"
                      size="small"
                      aria-label={`Add question: ${question}`}
                      disabledReason={
                        added
                          ? 'Already in your questions'
                          : full
                            ? `A draft holds at most ${QUESTION_LIMIT} questions`
                            : undefined
                      }
                      disabled={added || full}
                      onClick={() => void reported(addQuestion(deps, question))}
                    >
                      {added ? 'Added' : 'Add'}
                    </Button>
                  }
                />
              </div>
            )
          })}
        </div>
      ),
    },
  ]
}
