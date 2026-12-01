import { createFileRoute } from '@tanstack/react-router'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo } from 'react'
import { ApiError } from '../../api/errors'
import { errorText } from '../../features/decisions/actions'
import { decisionsApi } from '../../features/decisions/api'
import { deciderField } from '../../features/decisions/decider'
import {
  type DecisionDomain,
  areaWords,
  domainOptions,
  domainRequired,
  emptyDecisionForm,
  forSomeoneElse,
  pickedArea,
  NO_DOMAIN_CHOSEN,
  readDecisionForm,
  toDecisionInput,
} from '../../features/decisions/form'
import { DECISIONS_PATH, decisionPath, type Decision } from '../../features/decisions/types'
import { improvementApi } from '../../features/improvement/api'
import { AppLink, LoadFailed, Note, StateView, foldText } from '../../patterns'
import {
  decideRequestPath,
  decisionRequestsApi,
  type DecisionRequest,
} from '../../features/decisions/requests'
import { FormPage, type FormSection, type FormValues } from '../../patterns/FormPage'
import { toast } from '../../patterns/toast'
import { knowledgeOn, useKnowledgeBack } from '../../features/knowledge/tabs'
import { useValidatedSearch } from '../../useValidatedSearch'

interface NewDecisionSearch {
  supersedes?: string
  area?: string
  about?: string
  topic?: string
}

const text = (value: unknown) => (typeof value === 'string' && value !== '' ? value : undefined)

function validateSearch(raw: Record<string, unknown>): NewDecisionSearch {
  const supersedes = text(raw.supersedes)
  const area = text(raw.area)
  const about = text(raw.about)
  const topic = text(raw.topic)
  return {
    ...(topic ? { topic } : {}),
    ...(supersedes ? { supersedes } : {}),
    ...(area ? { area } : {}),
    ...(about ? { about } : {}),
  }
}

const SMALL_WORDS = new Set([
  'about',
  'above',
  'below',
  'from',
  'with',
  'that',
  'this',
  'what',
  'when',
  'which',
])

function topicWords(about: string): string[] {
  return foldText(about)
    .split(/[^\p{L}\p{N}]+/u)
    .filter((w) => w.length >= 4 && !SMALL_WORDS.has(w))
}

function openRequestFor(
  requests: readonly DecisionRequest[],
  area: string | undefined,
  about: string | undefined,
): DecisionRequest | null {
  if (!about) return null
  const words = topicWords(about)
  if (words.length === 0) return null
  return (
    requests.find((r) => {
      if (!r.can_decide) return false
      if (area !== undefined && r.domain_name !== null && r.domain_name !== area) return false
      const question = foldText(r.question)
      return words.some((w) => question.includes(w))
    }) ?? null
  )
}

export const Route = createFileRoute('/decisions/new')({
  validateSearch,
  component: NewDecisionRoute,
})

interface FormData {
  domains: DecisionDomain[]
  predecessor: Decision | null
  openRequest: DecisionRequest | null
}

const REVIEW_DATE = { regex: '^\\d{4}-\\d{2}-\\d{2}$', message: 'Use a date like 2027-01-31.' }

function recordedText(row: Decision): string {
  return row.status === 'pending'
    ? `Decision recorded. It binds once ${row.decided_by_name} confirms it.`
    : 'Decision recorded. It is binding now.'
}

function NewDecisionRoute() {
  const decisionsBack = useKnowledgeBack('decisions', DECISIONS_PATH)
  const { api, bootstrap } = Route.useRouteContext()
  const isAdmin = bootstrap.user.is_admin
  const words = areaWords(knowledgeOn(bootstrap))
  const client = useMemo(() => decisionsApi(api), [api])
  const memory = useMemo(() => improvementApi(api), [api])
  const queryClient = useQueryClient()
  const navigate = Route.useNavigate()
  const { supersedes, area, about, topic } = useValidatedSearch(Route)
  const superseding = supersedes !== undefined
  const requests = useMemo(() => decisionRequestsApi(api), [api])

  const query = useQuery({
    queryKey: ['decisions', 'form', supersedes ?? '', area ?? '', about ?? ''],
    queryFn: async (): Promise<FormData> => {
      const [domains, predecessor, routed] = await Promise.all([
        client.decisionDomains().then((owned) => owned ?? memory.domains()),
        supersedes ? client.detail(supersedes) : Promise.resolve(null),
        !supersedes && (area || about)
          ? requests.list({ scope: 'routed', status: 'open' }).catch(() => null)
          : Promise.resolve(null),
      ])
      return {
        domains,
        predecessor,
        openRequest: openRequestFor(routed?.items ?? [], area, about),
      }
    },
    retry: false,
  })

  const submit = async (values: FormValues) => {
    const form = readDecisionForm(values)
    if (domainRequired(superseding, isAdmin) && form.domain_id === NO_DOMAIN_CHOSEN) {
      throw new ApiError(`${words.choose}.`, 422, [
        { field: 'domain_id', message: `${words.choose}.` },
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
        label: words.label,
        required: domainRequired(superseding, isAdmin),
        options: domainOptions(data.domains, superseding, isAdmin, words),
      },
      deciderField(client, bootstrap.user, {
        areaOf: (values) => pickedArea(values, data.predecessor?.domain_id),
      }),
      {
        kind: 'text',
        name: 'review_by',
        label: 'Review by',
        placeholder: 'YYYY-MM-DD',
        pattern: REVIEW_DATE,
        help: 'When to check the decision still holds. Leave empty for no review date.',
      },
    ],
    values: {
      ...emptyDecisionForm(superseding, isAdmin, bootstrap.user.id ?? ''),
      ...(area && !superseding
        ? Object.fromEntries(
            data.domains
              .filter((domain) => domain.name === area)
              .slice(0, 1)
              .map((domain) => ['domain_id', domain.id]),
          )
        : {}),
    },
    submitLabel: superseding ? 'Supersede decision' : 'Record decision',
    submitDisabled: data.predecessor !== null && data.predecessor.status !== 'active',
    submitConfirm: (values) =>
      !forSomeoneElse(values.decided_by_user_id, bootstrap.user.id ?? '')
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
          : about
            ? `Record what was decided about ${about}, so every agent follows it.`
            : 'Record what was decided, so every agent follows it.',
        back:
          data.predecessor !== null
            ? { href: decisionPath(data.predecessor.id), label: data.predecessor.title }
            : topic && about
              ? { href: `/knowledge/topics/${encodeURIComponent(topic)}`, label: about }
              : decisionsBack,
      })}
      notes={(data) =>
        data.predecessor !== null && data.predecessor.status !== 'active' ? (
          <Note tone="warn">This decision is no longer binding, so it cannot be superseded.</Note>
        ) : data.openRequest ? (
          <Note tone="warn">
            {data.openRequest.requested_by_name ?? 'Someone'} already asked “
            {data.openRequest.question}”.{' '}
            <AppLink href={decideRequestPath(data.openRequest.id)}>
              Answer the request instead
            </AppLink>
            , so they hear back.
          </Note>
        ) : null
      }
      sections={(data) => [section(data)]}
      loading="Loading the decision form"
      failed={
        <LoadFailed
          what={superseding ? 'the decision to supersede' : 'the decision form'}
          query={query}
          notFound={
            <StateView
              state="not_found"
              message="The decision to supersede does not exist or you cannot see it."
            />
          }
        />
      }
    />
  )
}
