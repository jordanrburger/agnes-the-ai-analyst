import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import {
  AppLink,
  FactList,
  KnowledgeMap,
  KnowledgeMapExcerpt,
  KnowledgeMapExplorer,
  ListRow,
  SidePanelSection,
  StateView,
  type KnowledgeMapGroup,
  type KnowledgeMapLink,
  type KnowledgeMapNode,
  type KnowledgeMapPanel,
} from '../../patterns'
import {
  excerptAround,
  KNOWLEDGE_KEYS,
  knowledgeApi,
  relationLabel,
  subjectFacts,
  subjectName,
  typeLabel,
  type GraphClaim,
  type GraphSubject,
  type KnowledgeClient,
  type KnowledgeNeighbourhood,
  type KnowledgeOverview,
} from './knowledge'
import type { FacetParam } from './state'

const FACET_OF_TYPE: Record<string, FacetParam> = {
  client: 'client',
  industry: 'industry',
  service_offering: 'offering',
  doc_type: 'doctype',
}

const COLLAPSED_KEY = 'library-knowledge-map-collapsed'
const STALE_MS = 5 * 60_000

const fmt = new Intl.NumberFormat()

export interface KnowledgeFolder {
  name: string
  slug: string
}

function readCollapsed(): boolean {
  try {
    return window.localStorage.getItem(COLLAPSED_KEY) === '1'
  } catch {
    return false
  }
}

function writeCollapsed(collapsed: boolean) {
  try {
    if (collapsed) window.localStorage.setItem(COLLAPSED_KEY, '1')
    else window.localStorage.removeItem(COLLAPSED_KEY)
  } catch {
    return
  }
}

export function useKnowledge(api: ApiClient, enabled: boolean, entityId: string | undefined) {
  const client = useMemo(() => knowledgeApi(api), [api])
  const overview = useQuery({
    queryKey: KNOWLEDGE_KEYS.overview,
    queryFn: client.overview,
    enabled,
    staleTime: STALE_MS,
  })
  const neighbourhood = useQuery({
    queryKey: KNOWLEDGE_KEYS.entity(entityId ?? ''),
    queryFn: () => client.neighbourhood(entityId!),
    enabled: enabled && entityId !== undefined,
    staleTime: STALE_MS,
  })
  const claims = useQuery({
    queryKey: KNOWLEDGE_KEYS.claims(entityId ?? ''),
    queryFn: () => client.claims(entityId!),
    enabled: enabled && entityId !== undefined,
    staleTime: STALE_MS,
  })
  return { client, overview, neighbourhood, claims }
}

type Knowledge = ReturnType<typeof useKnowledge>

const summary = (overview: KnowledgeOverview) =>
  `${fmt.format(overview.total)} entities and ${fmt.format(overview.relationships)} relationships found in the documents you can read.`

const mapLabel = (brand: string, overview: KnowledgeOverview | undefined) =>
  overview
    ? `Map of what ${brand} knows: ${overview.groups
        .slice(0, 4)
        .map((g) => `${g.count} ${g.label.toLowerCase()}`)
        .join(', ')}`
    : `Loading the map of what ${brand} knows`

export function KnowledgeMapCard({
  brand,
  overview,
  failed,
  onDive,
}: {
  brand: string
  overview: KnowledgeOverview | undefined
  failed: boolean
  onDive: (entityId: string | null) => void
}) {
  const [collapsed, setCollapsed] = useState(readCollapsed)
  return (
    <KnowledgeMap
      title={`What ${brand} knows`}
      meta={
        overview
          ? `${summary(overview)} Pick one to dive in.`
          : 'Entities and relationships found in the documents you can read.'
      }
      label={mapLabel(brand, overview)}
      loading={!overview && !failed}
      failed={failed ? 'The map could not be loaded. Reload the page to try again.' : undefined}
      nodes={overview?.nodes ?? []}
      links={overview?.links ?? []}
      groups={overview?.groups ?? []}
      onSelect={(id) => {
        if (id) onDive(id)
      }}
      onExplore={overview ? () => onDive(null) : undefined}
      collapsed={collapsed}
      onCollapsedChange={(next) => {
        setCollapsed(next)
        writeCollapsed(next)
      }}
      height={340}
    />
  )
}

function facetFilter(subject: GraphSubject): { param: FacetParam; value: string } | null {
  const param = FACET_OF_TYPE[subject.type]
  if (!param) return null
  const alias = subject.aliases?.[0]
  return alias ? { param, value: alias.replace(/\|/g, ' ') } : null
}

interface ExplorerArgs {
  brand: string
  knowledge: Knowledge
  entityId: string | undefined
  claimId: string | undefined
  folderOf: (corpusId: string) => KnowledgeFolder | undefined
  onSelect: (id: string | null) => void
  onOpenClaim: (claimId: string | null) => void
  onShowInLibrary: (param: FacetParam, value: string) => void
  canShowInLibrary: (param: FacetParam, value: string) => boolean
  onClose: () => void
}

export function KnowledgeExplorer({
  brand,
  knowledge,
  entityId,
  claimId,
  folderOf,
  onSelect,
  onOpenClaim,
  onShowInLibrary,
  canShowInLibrary,
  onClose,
}: ExplorerArgs) {
  const overview = knowledge.overview.data
  const neighbourhood = knowledge.neighbourhood.data
  const subject = entityId
    ? (neighbourhood?.subjects.get(entityId) ?? overview?.subjects.get(entityId))
    : undefined
  const claim = claimId ? knowledge.claims.data?.find((c) => c.id === claimId) : undefined
  const candidate = subject ? facetFilter(subject) : null
  const filter = candidate && canShowInLibrary(candidate.param, candidate.value) ? candidate : null

  const panels: KnowledgeMapPanel[] = []
  if (entityId) {
    panels.push({
      key: 'entity',
      title: subject ? subjectName(subject) : 'Entity',
      subtitle: subject ? typeLabel(subject.type) : undefined,
      onClose: () => onSelect(null),
      actions: filter ? (
        <Button
          type="button"
          variant="secondary"
          size="small"
          onClick={() => onShowInLibrary(filter.param, filter.value)}
        >
          Show in Library
        </Button>
      ) : undefined,
      content: (
        <EntityBody
          entityId={entityId}
          subject={subject}
          neighbourhood={neighbourhood}
          neighbourhoodPending={knowledge.neighbourhood.isPending}
          neighbourhoodFailed={knowledge.neighbourhood.isError}
          claims={knowledge.claims.data}
          claimsPending={knowledge.claims.isPending}
          claimsFailed={knowledge.claims.isError}
          openClaimId={claimId ?? null}
          groups={overview?.groups ?? []}
          folderOf={folderOf}
          onSelect={onSelect}
          onOpenClaim={onOpenClaim}
        />
      ),
    })
  }
  if (entityId && claim) {
    const folder = folderOf(claim.corpus_id)
    panels.push({
      key: `doc:${claim.id}`,
      title: claim.document.name ?? claim.document.path ?? 'Document',
      subtitle: folder ? `In ${folder.name}` : undefined,
      onClose: () => onOpenClaim(null),
      content: <DocumentBody client={knowledge.client} claim={claim} folder={folder} />,
    })
  }

  return (
    <KnowledgeMapExplorer
      open
      onClose={onClose}
      title={`What ${brand} knows`}
      meta={overview ? summary(overview) : undefined}
      label={mapLabel(brand, overview)}
      nodes={overview?.nodes ?? []}
      links={overview?.links ?? []}
      groups={overview?.groups ?? []}
      selectedId={entityId ?? null}
      onSelect={onSelect}
      panels={panels}
    />
  )
}

function EntityBody({
  entityId,
  subject,
  neighbourhood,
  neighbourhoodPending,
  neighbourhoodFailed,
  claims,
  claimsPending,
  claimsFailed,
  openClaimId,
  groups,
  folderOf,
  onSelect,
  onOpenClaim,
}: {
  entityId: string
  subject: GraphSubject | undefined
  neighbourhood: KnowledgeNeighbourhood | undefined
  neighbourhoodPending: boolean
  neighbourhoodFailed: boolean
  claims: GraphClaim[] | undefined
  claimsPending: boolean
  claimsFailed: boolean
  openClaimId: string | null
  groups: readonly KnowledgeMapGroup[]
  folderOf: (corpusId: string) => KnowledgeFolder | undefined
  onSelect: (id: string | null) => void
  onOpenClaim: (claimId: string | null) => void
}) {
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
          onSelect={(id) => {
            if (id && id !== entityId) onSelect(id)
          }}
          height={180}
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
        description="Each line is quoted from a document you can read. Open one to see it in context."
      >
        {claimsPending ? (
          <StateView state="loading" message="Loading sources" />
        ) : claimsFailed || !claims ? (
          <StateView
            state="failed"
            message="The sources could not be loaded. Close and reopen to try again."
          />
        ) : claims.length === 0 ? (
          <StateView state="empty" message="No document you can read mentions it." />
        ) : (
          <div>
            {claims.map((claim) => (
              <ListRow
                key={claim.id}
                title={`“${claim.quote}”`}
                sub={[claim.document.name ?? claim.document.path, folderOf(claim.corpus_id)?.name]
                  .filter(Boolean)
                  .join(' · ')}
                clamp={3}
                selected={claim.id === openClaimId}
                onClick={() => onOpenClaim(claim.id === openClaimId ? null : claim.id)}
              />
            ))}
          </div>
        )}
      </SidePanelSection>
    </>
  )
}

function DocumentBody({
  client,
  claim,
  folder,
}: {
  client: KnowledgeClient
  claim: GraphClaim
  folder: KnowledgeFolder | undefined
}) {
  const preview = useQuery({
    queryKey: KNOWLEDGE_KEYS.preview(claim.corpus_id, claim.corpus_file_id),
    queryFn: () => client.preview(claim.corpus_id, claim.corpus_file_id),
    staleTime: STALE_MS,
  })
  const href = folder ? `/library/${folder.slug}/f/${claim.corpus_file_id}?from=library` : undefined
  return (
    <>
      {preview.isPending ? (
        <StateView state="loading" message="Loading the document" />
      ) : preview.isError ? (
        <StateView
          state="failed"
          message="The document could not be loaded. Open it to try again."
        />
      ) : (
        <KnowledgeMapExcerpt
          text={
            preview.data.text
              ? excerptAround(preview.data.text, claim.quote)
              : (preview.data.reason ?? 'There is no preview for this document yet.')
          }
          quote={preview.data.text ? claim.quote : ''}
        />
      )}
      {href && (
        <Button asChild variant="secondary" size="small">
          <AppLink href={href}>Open document</AppLink>
        </Button>
      )}
    </>
  )
}
