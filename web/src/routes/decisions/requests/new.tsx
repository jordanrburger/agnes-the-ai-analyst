import { createFileRoute } from '@tanstack/react-router'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo } from 'react'
import { ApiError } from '../../../api/errors'
import {
  decisionRequestsApi,
  REQUESTS_PATH,
  requestErrorText,
  requestPath,
  type DecisionRequestFiled,
} from '../../../features/decisions/requests'
import { improvementApi } from '../../../features/improvement/api'
import type { OpenQuestion } from '../../../features/improvement/types'
import { StateView } from '../../../patterns'
import { FormPage, type FormSection, type FormValues } from '../../../patterns/FormPage'
import { toast } from '../../../patterns/toast'

const NO_DOMAIN = '__none__'

interface NewRequestSearch {
  open_question?: string
}

function validateSearch(raw: Record<string, unknown>): NewRequestSearch {
  return typeof raw.open_question === 'string' && raw.open_question !== ''
    ? { open_question: raw.open_question }
    : {}
}

export const Route = createFileRoute('/decisions/requests/new')({
  validateSearch,
  component: NewDecisionRequestRoute,
})

interface FormData {
  domains: { id: string; name: string }[]
  question: OpenQuestion | null
}

const OUTCOME_TEXT: Record<DecisionRequestFiled['outcome'], string> = {
  created: 'Request sent to the people who decide for its domain.',
  voted: 'Someone already asked this. Your vote was added to their request.',
  already_voted: 'You already asked for this decision.',
  drafted: 'Saved as a draft. Confirm it to send it.',
}

function NewDecisionRequestRoute() {
  const { api } = Route.useRouteContext()
  const client = useMemo(() => decisionRequestsApi(api), [api])
  const memory = useMemo(() => improvementApi(api), [api])
  const queryClient = useQueryClient()
  const navigate = Route.useNavigate()
  const { open_question: openQuestionId } = Route.useSearch()

  const query = useQuery({
    queryKey: ['decision-requests', 'form', openQuestionId ?? ''],
    queryFn: async (): Promise<FormData> => {
      const [domains, questions] = await Promise.all([
        memory.domains(),
        openQuestionId ? memory.openQuestions(true) : Promise.resolve([]),
      ])
      const question = questions.find((q) => q.question_id === openQuestionId) ?? null
      if (openQuestionId && !question) throw new Error('question_not_found')
      return { domains: domains.map((d) => ({ id: d.id, name: d.name })), question }
    },
    retry: false,
  })

  const submit = async (values: FormValues) => {
    const domain = String(values.domain_id ?? NO_DOMAIN)
    const question = String(values.question ?? '').trim()
    const context = String(values.context ?? '').trim()
    let filed: DecisionRequestFiled
    try {
      filed = await client.file({
        question: openQuestionId ? null : question,
        open_question_id: openQuestionId ?? null,
        context: context || null,
        domain_id: domain === NO_DOMAIN ? null : domain,
        readings: [],
      })
    } catch (error) {
      if (error instanceof ApiError && error.fieldErrors.length > 0) throw error
      throw new Error(requestErrorText(error), { cause: error })
    }
    toast.success(OUTCOME_TEXT[filed.outcome])
    await queryClient.invalidateQueries({ queryKey: ['decision-requests'] })
    await queryClient.invalidateQueries({ queryKey: ['improvement', 'questions'] })
    await navigate({ to: requestPath(filed.request.id), ignoreBlocker: true })
  }

  const section = (data: FormData): FormSection => ({
    id: 'request',
    title: 'Request',
    fields: [
      data.question
        ? {
            kind: 'readonly' as const,
            name: 'question',
            label: 'Question',
            value: data.question.subject,
          }
        : {
            kind: 'text' as const,
            name: 'question',
            label: 'Question',
            required: true,
            maxLength: 500,
            help: 'The decision you need, as one question. If someone already asked it, your vote is added.',
          },
      {
        kind: 'multiline',
        name: 'context',
        label: 'Context',
        maxLength: 4000,
        help: 'What is at stake, where it came up, and the answers people are weighing.',
      },
      {
        kind: 'select',
        name: 'domain_id',
        label: 'Domain',
        options: [
          { value: NO_DOMAIN, label: 'Not sure (admins route it)' },
          ...data.domains.map((domain) => ({ value: domain.id, label: domain.name })),
        ],
        help: 'The people with decision rights on this domain are asked. Without one, admins are.',
      },
    ],
    values: { question: '', context: '', domain_id: NO_DOMAIN },
    submitLabel: 'Ask for a decision',
    onSubmit: submit,
  })

  return (
    <FormPage<FormData>
      query={query}
      header={() => ({
        eyebrow: 'Decisions',
        title: 'Ask for a decision',
        subtitle: 'Ask the people who decide for a domain to make a decision nobody has made yet.',
        back: { href: REQUESTS_PATH, label: 'Decision requests' },
      })}
      sections={(data) => [section(data)]}
      loading="Loading the request form"
      failed={
        <StateView
          state="failed"
          message={
            openQuestionId
              ? 'That open question no longer exists, or only admins can see it.'
              : 'Failed to load the request form.'
          }
        />
      }
    />
  )
}
