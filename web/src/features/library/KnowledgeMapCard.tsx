import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import {
  FactList,
  KnowledgeMap,
  ListRow,
  SidePanelSection,
  StateView,
  type IndexAside,
  type KnowledgeMapGroup,
  type KnowledgeMapLink,
  type KnowledgeMapNode,
} from '../../patterns'
import {
  KNOWLEDGE_KEYS,
  knowledgeApi,
  relationLabel,
  subjectFacts,
  subjectName,
  typeLabel,
  type GraphSubject,
  type KnowledgeClient,
  type KnowledgeOverview,
} from './knowledge'
import type { FacetParam } from './state'

const FACET_OF_TYPE: Record<string, FacetParam> = {
  client: 'client',
  industry: 'industry',
  service_offering: 'offering',
  doc_type: 'doctype',
}

const fmt = new Intl.NumberFormat()

export function useKnowledge(api: ApiClient, enabled: boolean, entityId: string | undefined) {
  const client = useMemo(() => knowledgeApi(api), [api])
  const overview = useQuery({
    queryKey: KNOWLEDGE_KEYS.overview,
    queryFn: client.overview,
    enabled,
    staleTime: 5 * 60_000,
  })
  const neighbourhood = useQuery({
    queryKey: KNOWLEDGE_KEYS.entity(entityId ?? ''),
    queryFn: () => client.neighbourhood(entityId!),
    enabled: enabled && entityId !== undefined,
    staleTime: 5 * 60_000,
  })
  return { client, overview, neighbourhood }
}

export function KnowledgeMapCard({
  brand,
  overview,
  failed,
  selectedId,
  onSelect,
}: {
  brand: string
  overview: KnowledgeOverview | undefined
  failed: boolean
  selectedId: string | null
  onSelect: (id: string | null) => void
}) {
  return (
    <KnowledgeMap
      title={`What ${brand} knows`}
      meta={
        overview
          ? `${fmt.format(overview.total)} entities and ${fmt.format(overview.relationships)} relationships found in the documents you can read. Pick one to see where it comes from.`
          : 'Entities and relationships found in the documents you can read.'
      }
      label={
        overview
          ? `Map of what ${brand} knows: ${overview.groups
              .slice(0, 4)
              .map((g) => `${g.count} ${g.label.toLowerCase()}`)
              .join(', ')}`
          : `Loading the map of what ${brand} knows`
      }
      loading={!overview && !failed}
      failed={failed ? 'The map could not be loaded. Reload the page to try again.' : undefined}
      nodes={overview?.nodes ?? []}
      links={overview?.links ?? []}
      groups={overview?.groups ?? []}
      selectedId={selectedId}
      onSelect={onSelect}
      height={340}
      expandable
    />
  )
}

function facetFilter(subject: GraphSubject): { param: FacetParam; value: string } | null {
  const param = FACET_OF_TYPE[subject.type]
  if (!param) return null
  const alias = subject.aliases?.find((a) => a.startsWith(`${subject.type}:`))
  return alias ? { param, value: alias } : null
}

interface KnowledgeAsideArgs {
  entityId: string
  client: KnowledgeClient
  overview: KnowledgeOverview | undefined
  neighbourhood:
    | { subjects: Map<string, GraphSubject>; edges: { src: string; dst: string; type: string }[] }
    | undefined
  neighbourhoodPending: boolean
  neighbourhoodFailed: boolean
  groups: readonly KnowledgeMapGroup[]
  fileHref: (corpusId: string, fileId: string) => string | undefined
  onSelect: (id: string | null) => void
  onShowInLibrary: (param: FacetParam, value: string) => void
  onClose: () => void
}

export function knowledgeAside(args: KnowledgeAsideArgs): IndexAside {
  const { entityId, overview, neighbourhood, onClose, onShowInLibrary } = args
  const subject = neighbourhood?.subjects.get(entityId) ?? overview?.subjects.get(entityId)
  const filter = subject ? facetFilter(subject) : null
  return {
    open: true,
    label: 'Entity',
    onClose,
    title: subject ? subjectName(subject) : 'Entity',
    subtitle: subject ? typeLabel(subject.type) : undefined,
    bar: filter
      ? {
          buttons: (
            <Button
              type="button"
              variant="secondary"
              size="small"
              onClick={() => onShowInLibrary(filter.param, filter.value)}
            >
              Show in Library
            </Button>
          ),
        }
      : undefined,
    focusKey: entityId,
    content: <EntityBody {...args} subject={subject} />,
  }
}

function EntityBody({
  entityId,
  client,
  neighbourhood,
  neighbourhoodPending,
  neighbourhoodFailed,
  groups,
  fileHref,
  onSelect,
  subject,
}: KnowledgeAsideArgs & { subject: GraphSubject | undefined }) {
  const claims = useQuery({
    queryKey: KNOWLEDGE_KEYS.claims(entityId),
    queryFn: () => client.claims(entityId),
    staleTime: 5 * 60_000,
  })

  const connections = useMemo(() => {
    if (!neighbourhood) return []
    return neighbourhood.edges
      .filter((e) => e.src === entityId || e.dst === entityId)
      .map((e) => {
        const otherId = e.src === entityId ? e.dst : e.src
        return { edge: e, other: neighbourhood.subjects.get(otherId) }
      })
      .filter((c): c is { edge: (typeof c)['edge']; other: GraphSubject } => c.other !== undefined)
      .sort(
        (a, b) =>
          a.other.type.localeCompare(b.other.type) ||
          subjectName(a.other).localeCompare(subjectName(b.other)),
      )
  }, [neighbourhood, entityId])

  const mini = useMemo(() => {
    if (!neighbourhood) return { nodes: [] as KnowledgeMapNode[], links: [] as KnowledgeMapLink[] }
    const nodes = [...neighbourhood.subjects.values()].map((s) => ({
      id: s.id,
      label: subjectName(s),
      group: s.type,
      weight: s.id === entityId ? 6 : 1 + (s.claim_count ?? 0) / 4,
    }))
    const links = neighbourhood.edges
      .filter((e) => neighbourhood.subjects.has(e.src) && neighbourhood.subjects.has(e.dst))
      .map((e) => ({ source: e.src, target: e.dst, label: relationLabel(e.type) }))
    return { nodes, links }
  }, [neighbourhood, entityId])

  const facts = subject ? subjectFacts(subject) : []

  if (neighbourhoodPending && !subject)
    return <StateView state="loading" message="Loading entity" />

  return (
    <>
      {mini.nodes.length > 1 && (
        <KnowledgeMap
          bare
          label={`${subject ? subjectName(subject) : 'This entity'} and what it connects to`}
          nodes={mini.nodes}
          links={mini.links}
          groups={groups}
          selectedId={entityId}
          onSelect={(id) => id && id !== entityId && onSelect(id)}
          height={200}
        />
      )}
      {facts.length > 0 && <FactList facts={facts} layout="columns" />}
      <SidePanelSection
        title={`Connected to ${connections.length > 0 ? connections.length : ''}`.trim()}
      >
        {neighbourhoodPending ? (
          <StateView state="loading" message="Loading connections" />
        ) : neighbourhoodFailed ? (
          <StateView
            state="failed"
            message="Its connections could not be loaded. Close and reopen to try again."
          />
        ) : connections.length === 0 ? (
          <StateView state="empty" message="Nothing you can read connects to it yet." />
        ) : (
          <div>
            {connections.map(({ edge, other }) => (
              <ListRow
                key={`${edge.type}:${other.id}`}
                title={subjectName(other)}
                sub={`${typeLabel(other.type)} · ${relationLabel(edge.type)}`}
                onClick={() => onSelect(other.id)}
              />
            ))}
          </div>
        )}
      </SidePanelSection>
      <SidePanelSection
        title="Where it comes from"
        description="Each line is quoted from a document you can read."
      >
        {claims.isPending ? (
          <StateView state="loading" message="Loading sources" />
        ) : claims.isError ? (
          <StateView
            state="failed"
            message="The sources could not be loaded. Close and reopen to try again."
          />
        ) : claims.data.length === 0 ? (
          <StateView state="empty" message="No document you can read mentions it." />
        ) : (
          <div>
            {claims.data.map((claim) => {
              const href = fileHref(claim.corpus_id, claim.corpus_file_id)
              const title = `“${claim.quote}”`
              const sub = claim.document.name ?? claim.document.path ?? 'Document'
              return href ? (
                <ListRow key={claim.id} href={href} title={title} sub={sub} clamp={3} />
              ) : (
                <ListRow key={claim.id} interactive={false} title={title} sub={sub} clamp={3} />
              )
            })}
          </div>
        )}
      </SidePanelSection>
    </>
  )
}
