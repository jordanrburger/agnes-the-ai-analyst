import '../../randomUuidPolyfill'
import { lazy, StrictMode, Suspense } from 'react'
import { createRoot } from 'react-dom/client'
import { TooltipProvider } from '@keboola/design'
import type { components } from '../../api/schema'
import { DetailPage, Note, StateView } from '../../patterns'
import type { FlowEdgeSpec, FlowNodeSpec } from '../../patterns/flowLayout'
import '../../../../app/web/static/style-custom.css'
import '../../../../app/web/static/css/design-tokens.css'
import '../../../../app/web/static/css/components.css'
import '../../styles.css'
import '../../patterns/patterns.css'

const FlowDiagram = lazy(() =>
  import('../../patterns/FlowDiagram').then((module) => ({ default: module.FlowDiagram })),
)

type MapData = components['schemas']['CollectionMapResponse']
type MapNode = MapData['nodes'][number]
type Chooser = {
  choices: { title: string; url: string }[]
  choices_next_url?: string | null
  choices_previous_url?: string | null
  current_url: string
}

function Outline({ data }: { data: MapData }) {
  const children = new Map<string | null, MapNode[]>()
  for (const node of data.nodes) {
    const key = node.parent_id ?? null
    children.set(key, [...(children.get(key) ?? []), node])
  }
  const branch = (parent: string | null, ancestors: Set<string>) => (
    <ul>
      {(children.get(parent) ?? []).map((node) => {
        if (ancestors.has(node.id)) return null
        const next = new Set(ancestors).add(node.id)
        return (
          <li key={node.id}>
            {node.locked ? (
              <>
                <span>🔒 {node.title}</span>{' '}
                {node.access_url && node.action_label ? (
                  <a href={node.access_url}>{node.action_label}</a>
                ) : (
                  <span className="tw:text-muted-foreground">Access required</span>
                )}
              </>
            ) : (
              <>
                <a href={node.url} aria-current={node.current ? 'page' : undefined}>
                  {node.title}
                </a>{' '}
                <span className="tw:text-muted-foreground">
                  {node.kind === 'page'
                    ? 'Page'
                    : node.kind === 'collection'
                      ? 'Collection'
                      : 'Artifact'}
                  {node.role ? ` · ${node.role}` : ''}
                  {node.current ? ' · You are here' : ''}
                  {node.cycle ? ' · Already on this path' : ''}
                </span>
                {node.explore_url && (
                  <>
                    {' '}
                    ·{' '}
                    <a href={node.explore_url}>
                      {node.path.length >= 8 && node.kind === 'collection'
                        ? 'Open as a new map root'
                        : node.has_more
                          ? 'Explore more'
                          : 'Explore branch'}
                    </a>
                  </>
                )}
                {node.settings_url && (
                  <>
                    {' '}
                    · <a href={node.settings_url}>You own this collection · Edit settings</a>
                  </>
                )}
                {children.has(node.id) && branch(node.id, next)}
              </>
            )}
          </li>
        )
      })}
    </ul>
  )
  return (
    <nav className="tw:wrap-anywhere" aria-label="Collection structure">
      {branch(null, new Set())}
    </nav>
  )
}

function CollectionMap({ data }: { data: MapData }) {
  const nodes: FlowNodeSpec[] = data.nodes.map((node) => ({
    id: node.id,
    shape: 'card',
    tone: 'flow',
    glyph: node.locked ? 'locked' : node.kind,
    title: node.title,
    kindLabel:
      node.kind === 'page' ? 'Page' : node.kind === 'collection' ? 'Collection' : 'Artifact',
    detail: node.locked
      ? (node.action_label ?? 'Access required')
      : [
          node.role,
          node.current ? 'You are here' : null,
          node.cycle ? 'Already on this path' : null,
        ]
          .filter(Boolean)
          .join(' · '),
    href: node.locked ? (node.access_url ?? undefined) : node.url,
  }))
  const edges: FlowEdgeSpec[] = data.edges.map((edge) => ({
    from: edge.source,
    to: edge.target,
    ...(edge.kind === 'reference' || edge.kind === 'related'
      ? { label: 'Link', reference: true }
      : {}),
  }))
  const toggle = new URL(location.href)
  const links =
    toggle.searchParams.get('include_links') === 'true' ||
    toggle.searchParams.get('include_links') === '1'
  toggle.searchParams.set('include_links', links ? 'false' : 'true')
  return (
    <DetailPage
      wide
      sectionsBar={false}
      query={{ data, isPending: false, isError: false }}
      header={() => ({
        title: data.root.title,
        eyebrow: 'Collection map',
        crumbs: data.nodes
          .filter((node) => !node.locked && node.ancestor)
          .map((node) => ({ href: node.url, label: node.title })),
        subtitle: 'Explore the collection structure. Your current location is highlighted.',
        back: { href: data.current_url, label: 'Back to document' },
        secondaryAction: (
          <a href={toggle.pathname + toggle.search}>
            {links ? 'Hide internal links' : 'Show internal links'}
          </a>
        ),
        ...(data.root.settings_url
          ? {
              primaryAction: (
                <a href={data.root.settings_url}>You own this collection · Edit settings</a>
              ),
            }
          : {}),
      })}
      loading={null}
      notFound={<p>Collection map not found.</p>}
      notes={() =>
        data.partial || data.has_more ? (
          <Note tone="neutral">
            This view shows a bounded part of the collection. Use Explore branch or the page links
            to continue.
          </Note>
        ) : null
      }
      sections={() => [
        {
          id: 'visual-map',
          title: 'Visual map',
          frame: false,
          body: (
            <Suspense
              fallback={<StateView state="loading" message="Drawing the collection map…" />}
            >
              <FlowDiagram
                label="Collection hierarchy"
                nodes={nodes}
                edges={edges}
                selectedId={data.current_id}
                focusSelected="auto"
                panOnDrag
              />
            </Suspense>
          ),
        },
        {
          id: 'outline',
          title: 'Structure and access',
          description:
            'Locked items show their title. Their children and content stay unavailable.',
          body: <Outline data={data} />,
          footer: (
            <nav aria-label="Map pages" className="tw:flex tw:gap-4">
              {data.previous_url && <a href={data.previous_url}>Previous items</a>}
              {data.next_url && <a href={data.next_url}>Next items</a>}
            </nav>
          ),
        },
      ]}
    />
  )
}

function CollectionChooser({ data }: { data: Chooser }) {
  return (
    <DetailPage
      query={{ data, isPending: false, isError: false }}
      header={() => ({
        title: 'Choose a collection',
        eyebrow: 'Collection map',
        back: { href: data.current_url, label: 'Back to document' },
      })}
      loading={null}
      notFound={null}
      sections={() => [
        {
          id: 'collections',
          title: 'Collections containing this artifact',
          body: (
            <nav className="tw:wrap-anywhere" aria-label="Choose collection">
              {data.choices.length === 0 && (
                <p>No accessible collections are available on this page.</p>
              )}
              <ul>
                {data.choices.map((choice) => (
                  <li key={choice.url}>
                    <a href={choice.url}>{choice.title}</a>
                  </li>
                ))}
              </ul>
              {data.choices_previous_url && (
                <a href={data.choices_previous_url}>Previous collections</a>
              )}{' '}
              {data.choices_next_url && <a href={data.choices_next_url}>More collections</a>}
            </nav>
          ),
        },
      ]}
    />
  )
}

document.documentElement.dataset.theme = matchMedia('(prefers-color-scheme: dark)').matches
  ? 'dark'
  : 'light'

const mount = document.getElementById('agnes-spa')
const bootstrap = document.getElementById('collection-map-data')
if (mount && bootstrap?.textContent) {
  const data = JSON.parse(bootstrap.textContent) as MapData | Chooser
  createRoot(mount).render(
    <StrictMode>
      <TooltipProvider>
        {'choices' in data ? <CollectionChooser data={data} /> : <CollectionMap data={data} />}
      </TooltipProvider>
    </StrictMode>,
  )
}
