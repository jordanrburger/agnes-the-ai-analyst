import { createFileRoute } from '@tanstack/react-router'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo } from 'react'
import { ApiError } from '../../api/errors'
import { errorText } from '../../features/decisions/actions'
import { decisionsApi } from '../../features/decisions/api'
import {
  decisionDomains,
  domainOptions,
  domainRequired,
  emptyDecisionForm,
  NO_DOMAIN_CHOSEN,
  readDecisionForm,
  toDecisionInput,
} from '../../features/decisions/form'
import { DECISIONS_PATH, decisionPath, type Decision } from '../../features/decisions/types'
import { improvementApi } from '../../features/improvement/api'
import type { Domain } from '../../features/improvement/types'
import { Note, StateView } from '../../patterns'
import { FormPage, type FormSection, type FormValues } from '../../patterns/FormPage'
import { toast } from '../../patterns/toast'

interface NewDecisionSearch {
  supersedes?: string
}

function validateSearch(raw: Record<string, unknown>): NewDecisionSearch {
  return typeof raw.supersedes === 'string' && raw.supersedes !== ''
    ? { supersedes: raw.supersedes }
    : {}
}

export const Route = createFileRoute('/decisions/new')({
  validateSearch,
  component: NewDecisionRoute,
})

interface FormData {
  domains: Domain[]
  predecessor: Decision | null
}

const REVIEW_DATE = { regex: '^\\d{4}-\\d{2}-\\d{2}$', message: 'Use a date like 2027-01-31.' }

function recordedText(row: Decision): string {
  return row.status === 'pending'
    ? `Decision recorded. It binds once ${row.decided_by_name} confirms it.`
    : 'Decision recorded. It is binding now.'
}

function NewDecisionRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const isAdmin = bootstrap.user.is_admin
  const client = useMemo(() => decisionsApi(api), [api])
  const memory = useMemo(() => improvementApi(api), [api])
  const queryClient = useQueryClient()
  const navigate = Route.useNavigate()
  const { supersedes } = Route.useSearch()
  const superseding = supersedes !== undefined

  const query = useQuery({
    queryKey: ['decisions', 'form', supersedes ?? ''],
    queryFn: async (): Promise<FormData> => {
      const [domains, domainIds, predecessor] = await Promise.all([
        memory.domains(),
        client.decisionDomainIds(),
        supersedes ? client.detail(supersedes) : Promise.resolve(null),
      ])
      return { domains: decisionDomains(domains, domainIds), predecessor }
    },
    retry: false,
  })

  const submit = async (values: FormValues) => {
    const form = readDecisionForm(values)
    if (domainRequired(superseding, isAdmin) && form.domain_id === NO_DOMAIN_CHOSEN) {
      throw new ApiError('Choose a domain.', 422, [
        { field: 'domain_id', message: 'Choose a domain.' },
      ])
    }
    const input = toDecisionInput(form, superseding)
    let created: Decision
    try {
      created = supersedes ? await client.supersede(supersedes, input) : await client.record(input)
    } catch (error) {
      if (error instanceof ApiError && error.fieldErrors.length > 0) throw error
      throw new Error(errorText(error), { cause: error })
    }
    toast.success(recordedText(created))
    await queryClient.invalidateQueries({ queryKey: ['decisions'] })
    await navigate({ to: decisionPath(created.id), ignoreBlocker: true })
  }

  const section = (data: FormData): FormSection => ({
    id: 'decision',
    title: 'Decision',
    fields: [
      ...(data.predecessor
        ? [
            {
              kind: 'readonly' as const,
              name: 'replaces',
              label: 'Replaces',
              value: data.predecessor.title,
            },
          ]
        : []),
      { kind: 'text', name: 'title', label: 'Title', required: true, maxLength: 200 },
      {
        kind: 'multiline',
        name: 'statement',
        label: 'Statement',
        required: true,
        maxLength: 2000,
        help: 'What was decided, phrased so an agent can follow it.',
      },
      { kind: 'multiline', name: 'rationale', label: 'Rationale', maxLength: 4000 },
      {
        kind: 'select',
        name: 'domain_id',
        label: 'Domain',
        required: domainRequired(superseding, isAdmin),
        options: domainOptions(data.domains, superseding, isAdmin),
      },
      {
        kind: 'text',
        name: 'decided_by_user_id',
        label: 'Decided by (user id)',
        placeholder: 'Leave empty if you decided it',
        help: 'Someone else decided it? Name them; it stays pending, and binds nothing, until they confirm.',
      },
      {
        kind: 'text',
        name: 'review_by',
        label: 'Review by',
        placeholder: 'YYYY-MM-DD',
        pattern: REVIEW_DATE,
        help: 'When to check the decision still holds. Leave empty for no review date.',
      },
    ],
    values: emptyDecisionForm(superseding, isAdmin),
    submitLabel: superseding ? 'Supersede decision' : 'Record decision',
    submitDisabled: data.predecessor !== null && data.predecessor.status !== 'active',
    submitConfirm: (values) =>
      String(values.decided_by_user_id ?? '').trim() === ''
        ? {
            title: superseding ? 'Supersede the decision now?' : 'Record this decision?',
            body: superseding
              ? 'The new decision binds at once, and the one it replaces stops binding.'
              : 'It binds at once, and every agent follows it.',
            label: superseding ? 'Supersede' : 'Record',
          }
        : {
            title: 'Record this decision for someone else?',
            body: 'It stays pending, and binds nothing, until the person you named confirms it.',
            label: 'Record',
          },
    onSubmit: submit,
  })

  return (
    <FormPage<FormData>
      query={query}
      header={(data) => ({
        eyebrow: 'Decisions',
        title: superseding ? 'Supersede a decision' : 'Record a decision',
        subtitle: superseding
          ? 'Record the decision that replaces this one.'
          : 'Record what was decided, so every agent follows it.',
        back:
          data.predecessor !== null
            ? { href: decisionPath(data.predecessor.id), label: data.predecessor.title }
            : { href: DECISIONS_PATH, label: 'Decisions' },
      })}
      notes={(data) =>
        data.predecessor !== null &&
        data.predecessor.status !== 'active' && (
          <Note tone="warn">This decision is no longer binding, so it cannot be superseded.</Note>
        )
      }
      sections={(data) => [section(data)]}
      loading="Loading the decision form"
      failed={
        <StateView
          state="failed"
          message={
            superseding
              ? 'The decision to supersede does not exist or you cannot see it.'
              : 'Failed to load the decision form.'
          }
        />
      }
    />
  )
}
