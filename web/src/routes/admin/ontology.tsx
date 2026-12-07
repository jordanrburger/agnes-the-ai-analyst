import { useQueries, useQuery, useQueryClient } from '@tanstack/react-query'
import { createFileRoute, Link } from '@tanstack/react-router'
import { useMemo, useState } from 'react'
import { ApiError } from '../../api/errors'
import { advancedSection } from '../../features/admin-ontology/advanced'
import {
  documentSample,
  ontologyApi,
  type CollectionFiles,
  type OntologyData,
} from '../../features/admin-ontology/api'
import { testSections } from '../../features/admin-ontology/check'
import type { StepDeps } from '../../features/admin-ontology/deps'
import { goalSections } from '../../features/admin-ontology/goal'
import { stepId, STEPS, type StepId } from '../../features/admin-ontology/model'
import { OntologyHelp } from '../../features/admin-ontology/OntologyHelp'
import { proposalSections } from '../../features/admin-ontology/proposal'
import { PublishButton, publishSections } from '../../features/admin-ontology/publish'
import { reviewSections } from '../../features/admin-ontology/review'
import { sampleRows, sampleSections } from '../../features/admin-ontology/sample'
import { StepButton } from '../../features/admin-ontology/StepButton'
import {
  draftStatus,
  failureMessage,
  GRAPH_OFF_MESSAGE,
} from '../../features/admin-ontology/status'
import { useDraftWriter } from '../../features/admin-ontology/useDraftWriter'
import { FactStrip, Note, PanelStepsIndicator, StateView } from '../../patterns'
import { AppLink } from '../../patterns/AppLink'
import { FormPage, type FormPageSection } from '../../patterns/FormPage'
import { useUrlSearchTerm } from '../../patterns/listState'
import { pluralize } from '../../patterns/pluralize'
import { useValidatedSearch } from '../../useValidatedSearch'

const SUBTITLE =
  'Build the list of things and connections the Knowledge Graph looks for, from your own documents, in six steps. Your work is saved to the draft as you go; nothing is live until you publish.'

const QUERY_KEY = ['admin-ontology'] as const
const IMPACT_STALE_MS = 5 * 60 * 1000

interface OntologySearch {
  step?: StepId
  type_q?: string
  sample_q?: string
  review_view?: string
}

const FILTER_PARAMS = ['type_q', 'sample_q', 'review_view'] as const

export const Route = createFileRoute('/admin/ontology')({
  validateSearch: (raw: Record<string, unknown>): OntologySearch => {
    const search: OntologySearch = {}
    if (raw.step !== undefined) search.step = stepId(raw.step)
    for (const param of FILTER_PARAMS) {
      if (raw[param]) search[param] = String(raw[param])
    }
    return search
  },
  component: AdminOntologyRoute,
})

function retryUnlessUnavailable(failureCount: number, error: Error): boolean {
  if (error instanceof ApiError && (error.status === 404 || error.status === 501)) return false
  return failureCount < 1
}

function AdminOntologyRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const step = stepId(useValidatedSearch(Route).step)
  const navigate = Route.useNavigate()
  const graphEnabled = bootstrap.graph === true
  const client = useMemo(() => ontologyApi(api), [api])
  const queryClient = useQueryClient()
  const ontology = useQuery({
    queryKey: QUERY_KEY,
    queryFn: client.load,
    retry: retryUnlessUnavailable,
    enabled: graphEnabled,
  })
  const { write, adopt, serialize } = useDraftWriter(client, QUERY_KEY)
  const [published, setPublished] = useState<string | null>(null)
  const [nameEdit, setNameEdit] = useState<string | null>(null)
  const [sampleDirty, setSampleDirty] = useState(false)
  const [sampleVersion, setSampleVersion] = useState(0)
  const typeSearch = useUrlSearchTerm('type_q')
  const sampleSearch = useUrlSearchTerm('sample_q')
  const reviewView = useUrlSearchTerm('review_view')
  const [seenStep, setSeenStep] = useState(step)
  if (seenStep !== step) {
    setSeenStep(step)
    setNameEdit(null)
    setSampleDirty(false)
  }

  const draft = ontology.data?.draft
  const sampleSignature = JSON.stringify(draft ? documentSample(draft) : [])
  const rows = useMemo(
    () => sampleRows(JSON.parse(sampleSignature) as ReturnType<typeof documentSample>),
    [sampleSignature],
  )

  const sampleCollections = useMemo(() => {
    const ids = new Set<string>()
    for (const entry of ontology.data ? documentSample(ontology.data.draft) : []) {
      ids.add(entry.collection_id)
    }
    for (const collection of ontology.data?.collections ?? []) ids.add(collection.id)
    return [...ids]
  }, [ontology.data])

  const fileQueries = useQueries({
    queries: sampleCollections.map((id) => ({
      queryKey: [...QUERY_KEY, 'files', id],
      queryFn: () => client.files(id),
      enabled: step === 'sample',
    })),
  })

  const files = new Map<string, CollectionFiles>()
  sampleCollections.forEach((id, index) => {
    const data = fileQueries[index]?.data
    if (data) files.set(id, data)
  })

  const impact = useQuery({
    queryKey: [...QUERY_KEY, 'impact', draft?.id, sampleSignature],
    staleTime: IMPACT_STALE_MS,
    queryFn: () => client.impact(draft?.id ?? ''),
    enabled: Boolean(draft) && (step === 'test' || step === 'publish'),
  })

  const goTo = (next: StepId) => void navigate({ search: { step: next } })
  const index = STEPS.findIndex((entry) => entry.id === step)
  const previous = STEPS[index - 1]
  const following = STEPS[index + 1]

  const publish = async (draftId: string) => {
    const result = await client.save(draftId)
    const notice = result.reread_notice as { message?: unknown } | null | undefined
    setPublished(typeof notice?.message === 'string' ? notice.message : null)
    await queryClient.invalidateQueries({ queryKey: QUERY_KEY, exact: true })
    return result
  }

  const stepSections = (data: OntologyData): FormPageSection[] => {
    const deps: StepDeps = {
      client,
      draft: data.draft,
      collections: data.collections,
      files,
      impact: {
        data: impact.data,
        failed: impact.isError,
        retry: () => void impact.refetch(),
      },
      write,
      adopt,
      serialize,
      goTo,
    }
    const current = {
      goal: () => goalSections(deps),
      sample: () =>
        sampleSections(deps, rows, {
          dirty: sampleDirty,
          version: sampleVersion,
          onDirtyChange: setSampleDirty,
          onReplaced: () => setSampleVersion((version) => version + 1),
          search: sampleSearch,
        }),
      proposal: () => proposalSections(deps, typeSearch),
      review: () => reviewSections(deps, typeSearch, reviewView),
      test: () => testSections(deps),
      publish: () => publishSections(deps, published, setNameEdit),
    }[step]()
    return [...current, advancedSection(deps)]
  }

  const failure = graphEnabled
    ? failureMessage(ontology.error)
    : { blocked: true, database: false, message: GRAPH_OFF_MESSAGE }

  return (
    <FormPage
      query={graphEnabled ? ontology : { isPending: false, isError: true }}
      header={(data) => ({
        eyebrow: 'Knowledge',
        title: 'Ontology builder',
        subtitle: SUBTITLE,
        help: <OntologyHelp />,
        status: draftStatus(data.draft),
        secondaryAction: previous ? (
          <StepButton kind="secondary" label="Back" onClick={() => goTo(previous.id)} />
        ) : undefined,
        primaryAction: following ? (
          <StepButton
            kind="primary"
            label={`Continue to ${following.label}`}
            onClick={() => goTo(following.id)}
          />
        ) : (
          <PublishButton
            draft={data.draft}
            renaming={nameEdit !== null && nameEdit !== data.draft.name}
            onPublish={() => publish(data.draft.id)}
          />
        ),
      })}
      notes={(data) => (
        <>
          {step !== 'review' && step !== 'publish' && !!data.draft.suggestions?.length && (
            <Note
              tone="neutral"
              actions={[{ label: 'Review suggestions', onClick: () => goTo('review') }]}
            >
              {pluralize(data.draft.suggestions.length, 'suggested type')} found in your documents.
            </Note>
          )}
          {data.typeMap && data.typeMap.types.length > 0 && (
            <FactStrip
              label="What this ontology has extracted"
              facts={data.typeMap.types.map((type) => ({ label: type.type, value: type.count }))}
            />
          )}
          <PanelStepsIndicator
            label="Ontology builder steps"
            steps={STEPS.map((entry) => entry.label)}
            current={index}
          />
        </>
      )}
      sections={stepSections}
      viewParams={FILTER_PARAMS}
      loading="Loading ontology…"
      failed={
        <StateView
          state={failure.blocked ? 'blocked' : 'failed'}
          size="page"
          titleAs="h1"
          title="Ontology builder"
          message={failure.message}
          action={
            !graphEnabled ? (
              <Link to="/admin/ontology" reloadDocument>
                Reload
              </Link>
            ) : failure.database ? (
              <AppLink href="/admin/database">Open Database</AppLink>
            ) : undefined
          }
        />
      }
    />
  )
}
