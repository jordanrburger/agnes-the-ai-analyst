import { createFileRoute } from '@tanstack/react-router'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo } from 'react'
import { ApiError } from '../../../../api/errors'
import { decisionsApi } from '../../../../features/decisions/api'
import { deciderField } from '../../../../features/decisions/decider'
import { forSomeoneElse } from '../../../../features/decisions/form'
import {
  decisionRequestsApi,
  requestErrorText,
  requestPath,
  type DecisionRequest,
  type DecisionRequestDecideInput,
  type DecisionRequestDecided,
} from '../../../../features/decisions/requests'
import type { Decision } from '../../../../features/decisions/types'
import { Note, StateView } from '../../../../patterns'
import { FormPage, type FormSection, type FormValues } from '../../../../patterns/FormPage'
import { toast } from '../../../../patterns/toast'

export const Route = createFileRoute('/decisions/requests/$request_id/decide')({
  component: DecideRequestRoute,
})

const RECORD = 'record'
const LINK = 'link'
const MEMORY_CONFLICT = 'memory_conflict'
const REVIEW_DATE = { regex: '^\\d{4}-\\d{2}-\\d{2}$', message: 'Use a date like 2027-01-31.' }

interface FormData {
  request: DecisionRequest
  active: Decision[]
}

function optional(value: unknown): string | null {
  const trimmed = String(value ?? '').trim()
  return trimmed === '' ? null : trimmed
}

function isConflict(request: DecisionRequest): boolean {
  return request.origin === MEMORY_CONFLICT
}

function conflictFields(request: DecisionRequest): FormSection['fields'] {
  if (!isConflict(request)) return []
  return [
    ...request.readings.map((reading, index) => ({
      kind: 'readonly' as const,
      name: `reading_${index}`,
      label: String(reading.label ?? ''),
      value: String(reading.statement ?? ''),
    })),
    {
      kind: 'select',
      name: 'memory_conflict_choice',
      label: 'Corporate memory keeps',
      required: true,
      options: [
        { value: 'new', label: 'The newer statement' },
        { value: 'current', label: 'What corporate memory says now' },
      ],
      help: 'The newer statement replaces the item in corporate memory; keeping what corporate memory says now rejects the change. The chosen statement becomes the decision, and either way the item stops being disputed.',
    },
  ]
}

function conflictChoice(values: FormValues): DecisionRequestDecideInput {
  const choice = values.memory_conflict_choice
  return choice === 'new' || choice === 'current' ? { memory_conflict_choice: choice } : {}
}

function decidedText(result: DecisionRequestDecided): string {
  return result.decision_status === 'pending'
    ? 'Decision recorded. The request closes once its decider confirms it.'
    : 'Decided. Everyone who asked is told.'
}

function DecideRequestRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => decisionRequestsApi(api), [api])
  const decisions = useMemo(() => decisionsApi(api), [api])
  const queryClient = useQueryClient()
  const navigate = Route.useNavigate()
  const { request_id: requestId } = Route.useParams()

  const managedActive = async (): Promise<Decision[]> => {
    const managed: Decision[] = []
    let offset = 0
    let more = true
    while (more) {
      const page = await decisions.list({ status: 'active', offset })
      managed.push(...page.items.filter((decision) => decision.can_manage))
      offset += page.items.length
      more = page.has_more && page.items.length > 0
    }
    return managed
  }

  const query = useQuery({
    queryKey: ['decision-requests', 'decide', requestId],
    queryFn: async (): Promise<FormData> => {
      const [request, active] = await Promise.all([client.detail(requestId), managedActive()])
      return { request, active }
    },
    retry: false,
  })

  const submit = async (values: FormValues) => {
    const body: DecisionRequestDecideInput =
      values.mode === LINK
        ? { link_decision_id: String(values.link_decision_id ?? ''), ...conflictChoice(values) }
        : {
            title: String(values.title ?? '').trim(),
            statement: optional(values.statement),
            rationale: optional(values.rationale),
            decided_by_user_id: optional(values.decided_by_user_id),
            review_by: optional(values.review_by),
            ...conflictChoice(values),
          }
    let result: DecisionRequestDecided
    try {
      result = await client.decide(requestId, body)
    } catch (error) {
      if (error instanceof ApiError && error.fieldErrors.length > 0) throw error
      throw new Error(requestErrorText(error), { cause: error })
    }
    toast.success(decidedText(result))
    await queryClient.invalidateQueries({ queryKey: ['decision-requests'] })
    await queryClient.invalidateQueries({ queryKey: ['decisions'] })
    await navigate({ to: requestPath(requestId), ignoreBlocker: true })
  }

  const recording = (values: FormValues) => values.mode !== LINK

  const section = (data: FormData): FormSection => ({
    id: 'decide',
    title: 'Decision',
    fields: [
      { kind: 'readonly', name: 'question', label: 'Question', value: data.request.question },
      ...conflictFields(data.request),
      {
        kind: 'select',
        name: 'mode',
        label: 'Answer with',
        required: true,
        options: [
          { value: RECORD, label: 'A new decision' },
          ...(data.active.length > 0 && !isConflict(data.request)
            ? [{ value: LINK, label: 'A decision that already exists' }]
            : []),
        ],
      },
      {
        kind: 'select',
        name: 'link_decision_id',
        label: 'Existing decision',
        required: true,
        visibleWhen: (values) => values.mode === LINK,
        options: data.active.map((decision) => ({ value: decision.id, label: decision.title })),
        help: 'Only active decisions in domains you decide for. The decision itself does not change; its owners are told.',
      },
      {
        kind: 'text',
        name: 'title',
        label: 'Title',
        required: true,
        maxLength: 200,
        visibleWhen: recording,
      },
      {
        kind: 'multiline',
        name: 'statement',
        label: 'Statement',
        required: true,
        maxLength: 2000,
        visibleWhen: (values) => recording(values) && !isConflict(data.request),
        help: 'What was decided, phrased so an agent can follow it.',
      },
      {
        kind: 'multiline',
        name: 'rationale',
        label: 'Rationale',
        maxLength: 4000,
        visibleWhen: recording,
      },
      deciderField(decisions, bootstrap.user, {
        visibleWhen: (values) => recording(values) && !isConflict(data.request),
        help: 'Someone else decided it? Pick them; the decision stays pending, and the request open, until they confirm.',
        areaOf: () => data.request.domain_id ?? undefined,
      }),
      {
        kind: 'text',
        name: 'review_by',
        label: 'Review by',
        placeholder: 'YYYY-MM-DD',
        pattern: REVIEW_DATE,
        visibleWhen: recording,
        help: 'When to check the decision still holds. Leave empty for no review date.',
      },
    ],
    values: {
      mode: RECORD,
      link_decision_id: data.active[0]?.id ?? '',
      title: data.request.question.slice(0, 200),
      statement: '',
      rationale: '',
      decided_by_user_id: bootstrap.user.id ?? '',
      review_by: '',
      memory_conflict_choice: '',
    },
    submitLabel: 'Decide',
    submitDisabled: !data.request.can_decide,
    submitConfirm: (values) =>
      values.mode === LINK
        ? {
            title: 'Answer with this decision?',
            body: 'The request closes as decided, and everyone who asked is told.',
            label: 'Answer',
          }
        : !forSomeoneElse(values.decided_by_user_id, bootstrap.user.id ?? '')
          ? {
              title: 'Record this decision?',
              body: 'It binds at once, every agent follows it, and the request closes as decided.',
              label: 'Record',
            }
          : {
              title: 'Record this decision for someone else?',
              body: 'It stays pending, and the request open, until the person you named confirms it.',
              label: 'Record',
            },
    onSubmit: submit,
  })

  return (
    <FormPage<FormData>
      query={query}
      header={(data) => ({
        eyebrow: 'Decision request',
        title: 'Decide this request',
        subtitle: 'Record the decision it asks for, or answer it with one that already exists.',
        back: { href: requestPath(data.request.id), label: data.request.question },
      })}
      notes={(data) =>
        !data.request.can_decide && (
          <Note tone="warn">
            This request is closed, waiting for a decider, or outside the domains you decide for.
          </Note>
        )
      }
      sections={(data) => [section(data)]}
      loading="Loading the request"
      failed={
        query.error instanceof ApiError &&
        (query.error.status === 404 || query.error.status === 403) ? (
          <StateView
            state="not_found"
            message="This request does not exist or you cannot see it."
          />
        ) : (
          <StateView state="failed" message="Failed to load the request. Reload to try again." />
        )
      }
    />
  )
}
