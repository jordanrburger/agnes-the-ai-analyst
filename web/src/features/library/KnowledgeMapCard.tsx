import { Button, ButtonInline } from '@keboola/design'
import { ChevronLeft, Link as LinkIcon, SparklesIcon } from '@keboola/design/icons'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useId, useMemo, useRef, useState, type CSSProperties } from 'react'
import type { ApiClient } from '../../api/client'
import {
  AppLink,
  FactList,
  KnowledgeMap,
  IconButton,
  KnowledgeMapExcerpt,
  KnowledgeMapExplorer,
  knowledgeMapColor,
  ListRow,
  ListSearch,
  matchesAllTerms,
  pluralize,
  QUICK_FILTER_THRESHOLD,
  readableFileName,
  SidePanelSection,
  StateView,
  type KnowledgeMapGroup,
  type KnowledgeMapLink,
  type KnowledgeMapNode,
  type KnowledgeMapPanel,
  type KnowledgeMapView,
} from '../../patterns'
import { askAgnes } from '../../patterns/askHandoff'
import { useMotionEnv } from '../../patterns/motion'
import { copyText } from '../../patterns/useCopy'
import {
  claimsByDocument,
  documentLabel,
  entitySummary,
  excerptAround,
  mergeMatches,
  groupConnections,
  graphUnavailable,
  refusedByViewAs,
  retryKnowledgeRead,
  pluralLabel,
  relationNote,
  sharedRelation,
  KNOWLEDGE_KEYS,
  knowledgeApi,
  relationLabel,
  subjectFacts,
  subjectName,
  typeLabel,
  type GraphClaim,
  type GraphSubject,
  type KnowledgeClient,
  type KnowledgeConnectionGroup,
  type KnowledgeNeighbourhood,
  type KnowledgeOverview,
  type SourceRecord,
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
    retry: retryKnowledgeRead,
  })
  const neighbourhood = useQuery({
    queryKey: KNOWLEDGE_KEYS.entity(entityId ?? ''),
    queryFn: () => client.neighbourhood(entityId!),
    enabled: enabled && entityId !== undefined,
    staleTime: STALE_MS,
    retry: retryKnowledgeRead,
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

export const summary = (overview: KnowledgeOverview) =>
  `${pluralize(overview.total, 'entity', 'entities')} and ${pluralize(overview.relationships, 'relationship')} found in the sources you can read.`

export const mapLabel = (brand: string, overview: KnowledgeOverview | undefined) =>
  overview
    ? `Map of what ${brand} knows: ${overview.groups
        .slice(0, 4)
        .map((g) => `${g.count} ${g.label.toLowerCase()}`)
        .join(', ')}`
    : `Loading the map of what ${brand} knows`

const VIEW_AS_MAP =
  "The map isn't available while viewing as someone else. Their own view of it isn't affected. Exit view-as to see yours."
const GRAPH_OFF =
  "The map isn't turned on for this workspace yet. Ask an administrator to turn on the knowledge graph."
const GRAPH_UNSUPPORTED =
  "The map isn't available on this workspace's setup. It needs the Postgres database, so ask an administrator about moving to it."
const VIEW_AS_SEARCH = "Search isn't available while viewing as someone else."
const VIEW_AS_CONNECTIONS = "Connections aren't available while viewing as someone else."

export function mapState(overview: KnowledgeOverview | undefined, error: unknown) {
  if (overview || !error) return {}
  if (refusedByViewAs(error)) return { blocked: VIEW_AS_MAP }
  const unavailable = graphUnavailable(error)
  if (unavailable === 'off') return { blocked: GRAPH_OFF }
  if (unavailable === 'unsupported') return { blocked: GRAPH_UNSUPPORTED }
  return { failed: 'The map could not be loaded. Reload the page to try again.' }
}

export function KnowledgeMapCard({
  brand,
  overview,
  error,
  onDive,
  view,
  onViewChange,
}: {
  brand: string
  overview: KnowledgeOverview | undefined
  error: unknown
  onDive: (entityId: string | null) => void
  view: KnowledgeMapView
  onViewChange: (view: KnowledgeMapView) => void
}) {
  const [collapsed, setCollapsed] = useState(readCollapsed)
  return (
    <KnowledgeMap
      title={`What ${brand} knows`}
      meta={
        overview
          ? `${summary(overview)} Pick one to dive in.`
          : 'Entities and relationships found in the sources you can read.'
      }
      label={mapLabel(brand, overview)}
      loading={!overview && !error}
      {...mapState(overview, error)}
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
      view={view}
      onViewChange={onViewChange}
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
  onBack: (steps: number) => void
  linkTo: (entityId: string) => string
  onClose: () => void
  view: KnowledgeMapView
  onViewChange: (view: KnowledgeMapView) => void
}

const SEARCH_DELAY_MS = 220

interface TrailStep {
  id: string
  name: string
}

type TrailMove = { kind: 'push' } | { kind: 'back'; steps: number } | null

function useTrail(entityId: string | undefined, name: string | undefined) {
  const [trail, setTrail] = useState<TrailStep[]>([])
  const move = useRef<TrailMove>(null)
  const latestName = useRef(name)
  useEffect(() => {
    latestName.current = name
  }, [name])
  useEffect(() => {
    const expected = move.current
    const name = latestName.current
    move.current = null
    setTrail((previous) => {
      if (!entityId) return []
      const step = { id: entityId, name: name ?? '' }
      if (expected?.kind === 'back')
        return previous.slice(0, Math.max(1, previous.length - expected.steps))
      if (expected?.kind !== 'push' && previous[previous.length - 2]?.id === entityId)
        return previous.slice(0, -1)
      if (previous[previous.length - 1]?.id === entityId) return previous
      return [...previous, step]
    })
  }, [entityId])
  useEffect(() => {
    if (!entityId || !name) return
    setTrail((previous) =>
      previous.map((step, index) =>
        index === previous.length - 1 && step.id === entityId && step.name !== name
          ? { ...step, name }
          : step,
      ),
    )
  }, [entityId, name])
  return {
    trail,
    expectPush: () => {
      move.current = { kind: 'push' }
    },
    expectBack: (steps: number) => {
      move.current = { kind: 'back', steps }
    },
  }
}

function useDebounced(value: string, delay: number) {
  const [settled, setSettled] = useState(value)
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(value), delay)
    return () => window.clearTimeout(timer)
  }, [value, delay])
  return settled
}

function copyLink(href: string, name: string) {
  return copyText(href, {
    copied: `Link to ${name} copied`,
    failed: 'The link could not be copied. Copy it from the address bar instead.',
  })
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
  onBack,
  linkTo,
  onClose,
  view,
  onViewChange,
}: ExplorerArgs) {
  const overview = knowledge.overview.data
  const neighbourhood = knowledge.neighbourhood.data
  const subject = entityId
    ? (neighbourhood?.subjects.get(entityId) ?? overview?.subjects.get(entityId))
    : undefined
  const claim = claimId ? knowledge.claims.data?.items.find((c) => c.id === claimId) : undefined
  const candidate = subject ? facetFilter(subject) : null
  const filter = candidate && canShowInLibrary(candidate.param, candidate.value) ? candidate : null
  const name = subject ? subjectName(subject) : undefined
  const { trail, expectPush, expectBack } = useTrail(entityId, name)
  const previous = trail.length > 1 ? trail[trail.length - 2] : undefined
  const select = (id: string | null) => {
    if (id === (entityId ?? null)) return
    if (id) expectPush()
    onSelect(id)
  }
  const back = (steps: number) => {
    expectBack(steps)
    onBack(steps)
  }

  const [query, setQuery] = useState('')
  const term = useDebounced(query.trim(), SEARCH_DELAY_MS)
  const found = useQuery({
    queryKey: KNOWLEDGE_KEYS.search(term),
    queryFn: () => knowledge.client.search(term),
    enabled: term.length >= 2,
    staleTime: STALE_MS,
    retry: retryKnowledgeRead,
  })
  const results = useMemo(() => {
    const wanted = query.trim()
    if (!wanted) return undefined
    return mergeMatches(wanted, overview?.nodes ?? [], term === wanted ? (found.data ?? []) : [])
  }, [query, term, found.data, overview])
  const resultsNote = refusedByViewAs(found.error)
    ? VIEW_AS_SEARCH
    : found.isError
      ? 'Search could not reach everything Agnes knows, so only what is on the map is shown. Try again in a moment.'
      : undefined

  const panels: KnowledgeMapPanel[] = []
  if (entityId) {
    panels.push({
      key: 'entity',
      title: name ?? 'Entity',
      subtitle: subject ? typeLabel(subject.type) : undefined,
      onClose: () => select(null),
      leading: previous ? (
        <IconButton
          variant="invisible"
          size="icon-sm"
          label={`Back to ${previous.name || 'the previous one'}`}
          onClick={() => back(1)}
        >
          <ChevronLeft />
        </IconButton>
      ) : undefined,
      above:
        trail.length > 1 ? (
          <ol className="knowledge-explorer__trail" aria-label="Where you came from">
            {trail.slice(0, -1).map((step, index, shown) => (
              <li key={`${index}:${step.id}`}>
                <ButtonInline onClick={() => back(shown.length - index)}>
                  {step.name || 'Previous'}
                </ButtonInline>
                {index < shown.length - 1 && <span aria-hidden="true">›</span>}
              </li>
            ))}
          </ol>
        ) : undefined,
      toolbar: subject ? (
        <div className="knowledge-explorer__toolbar">
          <Button
            type="button"
            variant="primary"
            size="small"
            onClick={() => askAgnes(`What do we know about ${name}?`)}
          >
            <SparklesIcon aria-hidden size={14} />
            Ask Agnes
          </Button>
          {filter && (
            <Button
              type="button"
              variant="secondary"
              size="small"
              onClick={() => onShowInLibrary(filter.param, filter.value)}
            >
              Show in Library
            </Button>
          )}
          <Button
            type="button"
            variant="secondary"
            size="small"
            onClick={() => void copyLink(linkTo(entityId), name ?? 'this')}
          >
            <LinkIcon aria-hidden size={14} />
            Copy link
          </Button>
        </div>
      ) : undefined,
      content: (
        <EntityBody
          entityId={entityId}
          subject={subject}
          neighbourhood={neighbourhood}
          neighbourhoodPending={knowledge.neighbourhood.isPending}
          neighbourhoodFailed={knowledge.neighbourhood.isError}
          neighbourhoodBlocked={refusedByViewAs(knowledge.neighbourhood.error)}
          claims={knowledge.claims.data?.items}
          claimsMore={knowledge.claims.data?.more ?? false}
          claimsPending={knowledge.claims.isPending}
          claimsFailed={knowledge.claims.isError}
          openClaimId={claimId ?? null}
          groups={overview?.groups ?? []}
          folderOf={folderOf}
          onSelect={select}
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
      content: claim.source_record ? (
        <SourceRecordBody record={claim.source_record} quote={claim.quote} />
      ) : (
        <DocumentBody client={knowledge.client} claim={claim} folder={folder} />
      ),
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
      onSelect={select}
      panels={panels}
      query={query}
      onQueryChange={setQuery}
      results={results}
      resultsNote={resultsNote}
      onAsk={(question) => askAgnes(question)}
      view={view}
      onViewChange={onViewChange}
      {...mapState(overview, knowledge.overview.error)}
    />
  )
}

function EntityBody({
  entityId,
  subject,
  neighbourhood,
  neighbourhoodPending,
  neighbourhoodFailed,
  neighbourhoodBlocked,
  claims,
  claimsMore,
  claimsPending,
  claimsFailed,
  openClaimId,
  groups: mapGroups,
  folderOf,
  onSelect,
  onOpenClaim,
}: {
  entityId: string
  subject: GraphSubject | undefined
  neighbourhood: KnowledgeNeighbourhood | undefined
  neighbourhoodPending: boolean
  neighbourhoodFailed: boolean
  neighbourhoodBlocked: boolean
  claims: GraphClaim[] | undefined
  claimsMore: boolean
  claimsPending: boolean
  claimsFailed: boolean
  openClaimId: string | null
  groups: readonly KnowledgeMapGroup[]
  folderOf: (corpusId: string) => KnowledgeFolder | undefined
  onSelect: (id: string | null) => void
  onOpenClaim: (claimId: string | null) => void
}) {
  const keepDocuments = subject?.type === 'document'
  const groups = useMemo(
    () => (neighbourhood ? groupConnections(entityId, neighbourhood, keepDocuments) : []),
    [neighbourhood, entityId, keepDocuments],
  )
  const sources = useMemo(() => (claims ? claimsByDocument(claims) : []), [claims])

  const mini = useMemo(() => {
    if (!neighbourhood) return { nodes: [] as KnowledgeMapNode[], links: [] as KnowledgeMapLink[] }
    const shown = [...neighbourhood.subjects.values()].filter(
      (s) => s.id === entityId || keepDocuments || s.type !== 'document',
    )
    const ids = new Set(shown.map((s) => s.id))
    const nodes = shown.map((s) => ({
      id: s.id,
      label: subjectName(s),
      group: s.type,
      weight: s.id === entityId ? 6 : 1 + (s.claim_count ?? 0) / 4,
    }))
    const links = neighbourhood.edges
      .filter((e) => ids.has(e.src) && ids.has(e.dst))
      .map((e) => ({ source: e.src, target: e.dst, label: relationLabel(e.type) }))
    return { nodes, links }
  }, [neighbourhood, entityId, keepDocuments])

  const summaryText =
    subject && !neighbourhoodPending && !claimsPending
      ? entitySummary(subject, groups, claimsFailed ? null : sources.length, claimsMore)
      : null

  const facts =
    subject && !neighbourhoodPending && !claimsPending
      ? subjectFacts(subject, { inSummary: summaryText !== null })
      : []

  if (neighbourhoodPending && !subject)
    return <StateView state="loading" message="Loading entity" />

  return (
    <>
      {summaryText && <p className="knowledge-explorer__summary">{summaryText}</p>}
      {mini.nodes.length > 1 && (
        <KnowledgeMap
          bare
          label={`${subject ? subjectName(subject) : 'This entity'} and what it connects to`}
          nodes={mini.nodes}
          links={mini.links}
          groups={mapGroups}
          selectedId={entityId}
          onSelect={(id) => {
            if (id && id !== entityId) onSelect(id)
          }}
          height={180}
        />
      )}
      {facts.length > 0 && <FactList facts={facts} layout="columns" />}
      {neighbourhoodPending ? (
        <StateView state="loading" message="Loading connections" />
      ) : neighbourhoodBlocked ? (
        <StateView state="blocked" message={VIEW_AS_CONNECTIONS} />
      ) : neighbourhoodFailed ? (
        <StateView
          state="failed"
          message="Its connections could not be loaded. Close and reopen to try again."
        />
      ) : groups.length === 0 ? (
        <SidePanelSection title="Connections">
          <StateView
            state="empty"
            message={
              neighbourhood?.capped
                ? 'More is linked to it than the panel loads. Search the map to find a specific connection.'
                : sources.length > 0
                  ? 'Only the documents below mention it.'
                  : 'Nothing you can read connects to it yet.'
            }
          />
        </SidePanelSection>
      ) : (
        <>
          {neighbourhood?.capped && (
            <p className="knowledge-group__note">
              More is linked than the panel loads. Search the map to find a specific one.
            </p>
          )}
          {groups.map((group) => (
            <ConnectionSection
              key={`${entityId}:${group.type}`}
              group={group}
              subjectType={subject?.type ?? ''}
              mapGroups={mapGroups}
              capped={neighbourhood?.capped ?? false}
              onSelect={onSelect}
            />
          ))}
        </>
      )}
      <SidePanelSection
        title="Where it comes from"
        description={
          claimsMore
            ? `The first ${claims?.length ?? 0} quotes from sources you can read. Open one to see it in context.`
            : 'Quoted from sources you can read. Open a quote to see it in context.'
        }
      >
        {claimsPending ? (
          <StateView state="loading" message="Loading sources" />
        ) : claimsFailed || !claims ? (
          <StateView
            state="failed"
            message="The sources could not be loaded. Close and reopen to try again."
          />
        ) : sources.length === 0 ? (
          <StateView state="empty" message="No source you can read mentions it." />
        ) : (
          <div className="knowledge-sources">
            {sources.map((source) => {
              const folder = folderOf(source.corpusId)?.name
              const label = readableFileName(documentLabel(source.name))
              return (
                <section key={source.key} className="knowledge-source" aria-label={label}>
                  <h4 className="knowledge-source__doc">
                    <span className="knowledge-source__name">{label}</span>
                    {folder && <span className="knowledge-source__folder">{folder}</span>}
                  </h4>
                  {source.claims.map((claim) => (
                    <ListRow
                      key={claim.id}
                      title={`“${claim.quote}”`}
                      clamp={3}
                      selected={claim.id === openClaimId}
                      onClick={() => onOpenClaim(claim.id === openClaimId ? null : claim.id)}
                    />
                  ))}
                </section>
              )
            })}
          </div>
        )}
      </SidePanelSection>
    </>
  )
}

const ROWS_SHOWN = 6

function ConnectionSection({
  group,
  subjectType,
  mapGroups,
  capped,
  onSelect,
}: {
  group: KnowledgeConnectionGroup
  subjectType: string
  mapGroups: readonly KnowledgeMapGroup[]
  capped: boolean
  onSelect: (id: string | null) => void
}) {
  const [showAll, setShowAll] = useState(false)
  const [filter, setFilter] = useState('')
  const dark = useMotionEnv().dark
  const count = group.connections.length
  const shared = sharedRelation(group)
  const note = relationNote(group, subjectType)
  const filtering = count > QUICK_FILTER_THRESHOLD
  const matching = filter.trim()
    ? group.connections.filter((c) =>
        matchesAllTerms([subjectName(c.other), c.role ?? '', ...c.relations], filter),
      )
    : group.connections
  const shown = showAll || filter.trim() ? matching : matching.slice(0, ROWS_SHOWN)
  const kind = pluralLabel(group.type, 2).toLowerCase()
  const dot = knowledgeMapColor(mapGroups, group.type, dark)
  const headingId = useId()
  return (
    <section className="knowledge-group" aria-labelledby={headingId}>
      <div className="knowledge-group__head">
        <h3 id={headingId} className="knowledge-group__title">
          {count === 1 ? typeLabel(group.type) : pluralLabel(group.type, count)}
          <span className="knowledge-group__count">{count}</span>
        </h3>
        {note && <p className="knowledge-group__note">{note}</p>}
      </div>
      {filtering && (
        <ListSearch
          count={count}
          noun={{ one: typeLabel(group.type).toLowerCase(), other: kind }}
          value={filter}
          onChange={setFilter}
        />
      )}
      {filter.trim() && matching.length === 0 && (
        <p className="knowledge-group__note">
          {capped
            ? `None of the ${kind} loaded here match “${filter.trim()}”. More are linked than the panel loads, so search the map to find others.`
            : `No ${kind} match “${filter.trim()}”.`}
        </p>
      )}

      <div>
        {shown.map((c) => (
          <ListRow
            key={c.other.id}
            mark={
              <span
                className="knowledge-map__dot"
                style={{ '--knowledge-map-dot': dot } as CSSProperties}
                aria-hidden="true"
              />
            }
            title={subjectName(c.other)}
            sub={
              [c.role, shared ? null : c.relations.join(', ')].filter(Boolean).join(' · ') ||
              undefined
            }
            onClick={() => onSelect(c.other.id)}
          />
        ))}
      </div>
      {count > ROWS_SHOWN && !filter.trim() && (
        <Button
          type="button"
          variant="inline"
          size="small"
          className="knowledge-group__more"
          aria-expanded={showAll}
          onClick={() => setShowAll(!showAll)}
        >
          {showAll ? 'Show fewer' : `Show all ${count}`}
        </Button>
      )}
    </section>
  )
}

function SourceRecordBody({ record, quote }: { record: SourceRecord; quote: string }) {
  return (
    <>
      <KnowledgeMapExcerpt text={quote} quote={quote} />
      {record.url && (
        <Button asChild variant="secondary" size="small">
          <AppLink href={record.url}>Open {record.kind}</AppLink>
        </Button>
      )}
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
