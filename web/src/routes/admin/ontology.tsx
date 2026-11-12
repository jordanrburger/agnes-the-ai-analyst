import { AppLink } from '../../patterns/AppLink'
import { useQueries, useQuery, useQueryClient } from '@tanstack/react-query'
import { createFileRoute, Link } from '@tanstack/react-router'
import { useMemo, useState } from 'react'
import { ApiError } from '../../api/errors'
import {
  documentSample,
  edgeTypes,
  nodeTypes,
  ontologyApi,
  type CollectionFiles,
  type DryRun,
  type OntologyData,
} from '../../features/admin-ontology/api'
import {
  draftStatus,
  errorDetail,
  failureMessage,
  GRAPH_OFF_MESSAGE,
  ontologySections,
  sampleRows,
  SaveToSemanticLayerButton,
  typeRows,
  type PendingState,
  type SectionDeps,
  type SectionRows,
} from '../../features/admin-ontology/sections'
import { CodeBlock, FactStrip, Note, StateView } from '../../patterns'
import { FormPage } from '../../patterns/FormPage'
import { toast } from '../../patterns/toast'

const SUBTITLE =
  'Author the entity and relationship types the fact graph extracts against. An edit reaches new and changed documents. Existing documents change only when an admin starts a re-read.'

const QUERY_KEY = ['admin-ontology'] as const

export const Route = createFileRoute('/admin/ontology')({
  component: AdminOntologyRoute,
})

function retryUnlessUnavailable(failureCount: number, error: Error): boolean {
  if (error instanceof ApiError && (error.status === 404 || error.status === 501)) return false
  return failureCount < 1
}

function preview(data: OntologyData): string {
  const { name, node_types, edge_types } = data.draft
  return JSON.stringify({ name, node_types, edge_types }, null, 2)
}

function AdminOntologyRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const graphEnabled = bootstrap.graph === true
  const client = useMemo(() => ontologyApi(api), [api])
  const queryClient = useQueryClient()
  const ontology = useQuery({
    queryKey: QUERY_KEY,
    queryFn: client.load,
    retry: retryUnlessUnavailable,
    enabled: graphEnabled,
  })
  const [report, setReport] = useState<string | null>(null)
  const [dryRun, setDryRun] = useState<DryRun | null>(null)
  const [pending, setPending] = useState<PendingState>(null)

  const draft = ontology.data?.draft
  const entitySignature = JSON.stringify(draft ? nodeTypes(draft) : {})
  const relationshipSignature = JSON.stringify(draft ? edgeTypes(draft) : {})
  const sampleSignature = JSON.stringify(draft ? documentSample(draft) : [])
  const entities = useMemo(
    () => typeRows(JSON.parse(entitySignature) as ReturnType<typeof nodeTypes>),
    [entitySignature],
  )
  const relationships = useMemo(
    () => typeRows(JSON.parse(relationshipSignature) as ReturnType<typeof edgeTypes>),
    [relationshipSignature],
  )
  const sample = useMemo(
    () => sampleRows(JSON.parse(sampleSignature) as ReturnType<typeof documentSample>),
    [sampleSignature],
  )
  const rows: SectionRows = useMemo(
    () => ({ entities, relationships, sample }),
    [entities, relationships, sample],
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
    })),
  })

  const files = new Map<string, CollectionFiles>()
  sampleCollections.forEach((id, index) => {
    const data = fileQueries[index]?.data
    if (data) files.set(id, data)
  })

  const refresh = () => queryClient.invalidateQueries({ queryKey: QUERY_KEY, exact: true })

  const save = async (draftId: string) => {
    try {
      const result = await client.save(draftId)
      const slug = (result.model as { slug?: unknown }).slug
      setPending(null)
      await refresh()
      toast(
        typeof slug === 'string' ? `Saved as semantic model "${slug}"` : 'Saved to semantic layer',
        'success',
      )
      const notice = result.reread_notice as { message?: unknown } | null | undefined
      if (typeof notice?.message === 'string') toast(notice.message, 'info')
    } catch (error) {
      toast(errorDetail(error, 'Save failed'), 'error')
    }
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
        status: draftStatus(data.draft, pending),
        primaryAction: <SaveToSemanticLayerButton onSave={() => save(data.draft.id)} />,
      })}
      notes={(data) =>
        data.typeMap && data.typeMap.types.length > 0 ? (
          <FactStrip
            label="What this ontology has extracted"
            facts={data.typeMap.types.map((type) => ({ label: type.type, value: type.count }))}
          />
        ) : null
      }
      tabs={{
        label: 'Ontology builder',
        form: { id: 'create', title: 'Create' },
        others: (data) => [
          {
            id: 'preview',
            title: 'Preview',
            content: (
              <>
                <Note tone="neutral">
                  The draft Save will translate, validate, and create — not yet applied. Save folds
                  each relationship's evidence rule into its description.
                </Note>
                <CodeBlock code={preview(data)} label="Ontology preview" />
              </>
            ),
          },
        ],
      }}
      sections={(data) => {
        const deps: SectionDeps = {
          client,
          draft: data.draft,
          collections: data.collections,
          files,
          report,
          dryRun,
          imported: async (next) => {
            setReport(next)
            setDryRun(null)
            setPending('imported')
            await refresh()
            toast('Imported into the draft — press Save to publish', 'success')
          },
          edited: async () => {
            setDryRun(null)
            setPending('edited')
            await refresh()
            toast('Draft saved', 'success')
          },
          ranDryRun: setDryRun,
          rows,
        }
        return ontologySections(deps)
      }}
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
